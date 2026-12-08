import pytest
from conftest import SCENES, write_borders
from fleet_review import leftovers as lv
from fleet_review.sources import load_scenes
from fleet_review.state import scene_views


def views_of(data, store):
    scenes = load_scenes(data)
    return scenes, scene_views(scenes, store)


def gap_scenes(a_end=10.0, b_start=12.0):
    s = [dict(x) for x in SCENES]
    s[0]["end"] = a_end
    s[1]["start"] = b_start
    return s


def test_a_hole_of_two_seconds_is_a_leftover(tmp_path, store):
    write_borders(tmp_path, gap_scenes(10.0, 12.0))
    scenes, views = views_of(tmp_path, store)
    got = lv.find("ch1", scenes, views, store)
    assert [(x.start, x.end, x.before, x.after) for x in got] == [
        (10.0, 12.0, "ch1-s001", "ch1-s002")
    ]
    assert got[0].address == "10.000-12.000" and got[0].url == "/leftover/ch1/10.000-12.000"


def test_a_hole_under_two_seconds_is_ignored(tmp_path, store):
    write_borders(tmp_path, gap_scenes(10.0, 11.999))
    scenes, views = views_of(tmp_path, store)
    assert lv.find("ch1", scenes, views, store) == []


def test_a_shortened_scene_leaves_a_leftover_from_its_shown_border(data, store):
    # ch1-s002 shows 10..30; its corrected end 25 frees 25..30 before ch1-s003 (machine start 30)
    scenes = load_scenes(data)
    s2 = next(s for s in scenes if s.scene == "ch1-s002")
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=s2.sha256)
    views = scene_views(scenes, store)
    got = lv.find("ch1", scenes, views, store)
    assert [(x.start, x.end, x.before, x.after) for x in got] == [
        (25.0, 30.0, "ch1-s002", "ch1-s003")
    ]


def test_a_shortened_first_scene_leaves_one_at_the_extent_start(data, store):
    scenes = load_scenes(data)
    s1 = scenes[0]
    store.add("ch1-s001", "border.start", "set", 4.0, based_on=s1.sha256)
    views = scene_views(scenes, store)
    got = lv.find("ch1", scenes, views, store)
    assert [(x.start, x.end, x.before, x.after) for x in got] == [(0.0, 4.0, None, "ch1-s001")]


def test_a_stale_correction_shows_and_covers_the_machine_border(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 25.0, based_on="old-hash")  # stale: never applied
    views = scene_views(scenes, store)
    assert lv.find("ch1", scenes, views, store) == []


def test_a_skipped_stretch_covers(data, store):
    scenes = load_scenes(data)
    s2 = next(s for s in scenes if s.scene == "ch1-s002")
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=s2.sha256)
    store.add(
        "ch1-x001",
        "leftover",
        "set",
        {
            "chapter": "ch1",
            "as": "skip",
            "start": 25.0,
            "end": 30.0,
            "source_sha256": scenes[0].source_sha256,
        },
        based_on=scenes[0].source_sha256,
        producer="fleet-review",
        reason="nothing to describe here",
    )
    views = scene_views(scenes, store)
    assert lv.find("ch1", scenes, views, store) == []
    assert lv.coverage("ch1", scenes, views, store) == 100


def test_a_side_touching_a_skip_has_no_scene(tmp_path, store):
    write_borders(tmp_path, gap_scenes(10.0, 16.0))
    scenes, _ = views_of(tmp_path, store)
    store.add(
        "ch1-x001",
        "leftover",
        "set",
        {
            "chapter": "ch1",
            "as": "skip",
            "start": 10.0,
            "end": 13.0,
            "source_sha256": scenes[0].source_sha256,
        },
        based_on=scenes[0].source_sha256,
        producer="fleet-review",
    )
    views = scene_views(scenes, store)
    got = lv.find("ch1", scenes, views, store)
    assert [(x.start, x.end, x.before, x.after) for x in got] == [(13.0, 16.0, None, "ch1-s002")]


def test_a_hole_within_eps_of_two_seconds_counts(tmp_path, store):
    write_borders(tmp_path, gap_scenes(10.0, 11.9996))
    scenes, views = views_of(tmp_path, store)
    assert len(lv.find("ch1", scenes, views, store)) == 1


def test_a_neighbour_half_a_second_away_is_not_a_side(tmp_path, store):
    write_borders(tmp_path, gap_scenes(10.0, 16.0))
    scenes, _ = views_of(tmp_path, store)
    store.add(
        "ch1-x001",
        "leftover",
        "set",
        {"chapter": "ch1", "as": "skip", "start": 10.0, "end": 10.5},
        based_on=scenes[0].source_sha256,
    )
    views = scene_views(scenes, store)
    got = lv.find("ch1", scenes, views, store)
    assert [(x.start, x.end, x.before, x.after) for x in got] == [(10.5, 16.0, None, "ch1-s002")]
    store.add(
        "ch1-x002",
        "leftover",
        "set",
        {"chapter": "ch1", "as": "skip", "start": 15.5, "end": 16.0},
        based_on=scenes[0].source_sha256,
    )
    got = lv.find("ch1", scenes, views, store)
    assert [(x.start, x.end, x.before, x.after) for x in got] == [(10.5, 15.5, None, None)]


def test_coverage_rounds_down(tmp_path, store):
    write_borders(tmp_path, gap_scenes(10.0, 12.0))  # 2 s of 50 s: 96%
    scenes, views = views_of(tmp_path, store)
    assert lv.coverage("ch1", scenes, views, store) == 96


def test_two_chapters_do_not_mix(tmp_path, store):
    write_borders(tmp_path, SCENES, "ch1")
    d2 = [dict(x, scene=x["scene"].replace("ch1", "ch2")) for x in SCENES]
    d2[1]["start"] = 13.0
    write_borders(tmp_path, d2, "ch2")
    scenes, views = views_of(tmp_path, store)
    got = lv.all_leftovers(scenes, views, store)
    assert got["ch1"] == []
    assert [(x.chapter, x.start, x.end) for x in got["ch2"]] == [("ch2", 10.0, 13.0)]


def test_next_id_counts_reverted_rows_and_never_s_ids(store):
    c = store.add(
        "ch1-x001", "leftover", "set", {"chapter": "ch1", "as": "skip", "start": 1.0, "end": 4.0}
    )
    store.revert(c.id)
    store.add("ch1-s009", "border.end", "set", 3.0)
    assert lv.next_id(store, "ch1") == "ch1-x002"
    assert lv.next_id(store, "ch2") == "ch2-x001"


@pytest.mark.parametrize(
    "span",
    [
        "1-2",
        "a-b",
        "1.000",
        "-1.000-2.000",
        "nan-2.000",
        "2.000-1.000",
        "12345678.000-12345679.000",  # more than 7 digits of seconds: bounded, so the regex stays linear
        "0" * 5000,
    ],
)
def test_parse_address_refuses(span):
    with pytest.raises(ValueError):
        lv.parse_address(span)


def test_secs_and_clock():
    assert lv.secs(41.0) == "41" and lv.secs(28.5) == "28.5" and lv.secs(2.04) == "2"
    assert lv.clock(412.5) == "6:52" and lv.clock(3725) == "62:05"


def _skip_and_scene(data, store):
    base = load_scenes(data)[0]
    for sid, as_, a, b in (("ch1-x001", "scene", 25.0, 30.0), ("ch1-x002", "skip", 30.0, 33.0)):
        store.add(
            sid,
            "leftover",
            "set",
            {"chapter": "ch1", "as": as_, "start": a, "end": b},
            based_on=base.source_sha256,
            producer="fleet-review",
        )
    s = {x.scene: x for x in load_scenes(data, store)}["ch1-x001"]
    store.add("ch1-x001", "border.start", "confirm", 25.0, based_on=s.sha256)
    store.add("ch1-x001", "border.end", "confirm", 30.0, based_on=s.sha256)


def test_export_writes_a_confirmed_leftover_scene_and_skipped_stretches(data, store):
    import json

    from fleet_review.export import export

    _skip_and_scene(data, store)
    export(data, store)
    doc = json.loads((data / "ch1" / "borders.confirmed.json").read_text(encoding="utf-8"))
    want = {"scene": "ch1-x001", "event": "", "kind": "leftover", "start": 25.0, "end": 30.0}
    assert want in doc["scenes"]
    assert doc["skipped"] == [{"id": "ch1-x002", "start": 30.0, "end": 33.0}]


def test_export_has_no_skipped_key_without_skips(data, store):
    import json

    from fleet_review.export import export

    export(data, store)
    doc = json.loads((data / "ch1" / "borders.confirmed.json").read_text(encoding="utf-8"))
    assert "skipped" not in doc


def test_next_id_keeps_counting_past_999(store):
    for sid in ("ch1-x999", "ch1-x1000"):
        store.add(
            sid, "leftover", "set", {"chapter": "ch1", "as": "skip", "start": 1.0, "end": 4.0}
        )
    assert lv.next_id(store, "ch1") == "ch1-x1001"


def test_match_takes_a_difference_of_exactly_eps():
    from fleet_review.state import EPS

    lo = lv.Leftover("ch1", 0.0, 2.0, None, None)
    assert lv.match([lo], EPS, 2.0) == lo
    assert lv.match([lo], 0.0006, 2.0) is None
