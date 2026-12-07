import json
from pathlib import Path

import pytest
from conftest import SCENES, write_borders
from fleet_review.sources import (
    SourceError,
    canonical_sha,
    import_manifests,
    load_card_draft,
    load_scenes,
    validate_card,
)

CARD = {
    "time_of_day": "day",
    "setting": "a stone courtyard",
    "lighting": "bright sun, hard shadows",
    "recurring_people": [
        {"label": "Z", "appearance": "tall person, red coat"},
        {"appearance": "small winged figure"},
    ],
    "recurring_objects": ["a wooden cart"],
}


def test_load_scenes_sorted_with_hashes(data):
    scenes = load_scenes(data)
    assert [s.scene for s in scenes] == ["ch1-s001", "ch1-s002", "ch1-s003"]
    s = scenes[1]
    assert (s.chapter, s.kind, s.start, s.end, s.cuts) == ("ch1", "evt", 10.0, 30.0, (15.0, 20.0))
    assert s.producer == "test" and s.source == "src.mkv"


def test_scene_sha_ignores_explanatory_fields():
    from fleet_review.sources import border_sha

    base = {"scene": "a", "event": "e1", "kind": "evt", "start": 1.0, "end": 2.0}
    noisy = dict(base, reasons=["snapped +0.05 s"], explain={"k": 1}, cuts=[1.5], confidence="low")
    assert border_sha(noisy) == border_sha(base)
    for key, val in (("start", 1.5), ("end", 2.5), ("event", "e2"), ("kind", "movie")):
        assert border_sha(dict(base, **{key: val})) != border_sha(base)


def test_loaded_scene_sha_is_the_border_sha(data):
    from fleet_review.sources import border_sha

    assert load_scenes(data)[1].sha256 == border_sha(SCENES[1])


def test_bad_borders_file_names_the_file(data):
    (data / "ch1" / "borders.json").write_text('{"chapter": "ch1", "scenes": [', encoding="utf-8")
    with pytest.raises(SourceError, match="borders.json"):
        load_scenes(data)


def test_a_scene_must_start_before_it_ends(data):
    write_borders(data, [dict(SCENES[1], start=30.0, end=10.0)])
    with pytest.raises(SourceError, match="ch1-s002"):
        load_scenes(data)


def test_validate_card_relabels_people_and_checks_fields():
    card = validate_card(CARD)
    assert [p["label"] for p in card["recurring_people"]] == ["A", "B"]
    with pytest.raises(ValueError, match="time_of_day"):
        validate_card(dict(CARD, time_of_day="noonish"))
    with pytest.raises(ValueError, match="setting"):
        validate_card(dict(CARD, setting=""))
    with pytest.raises(ValueError, match="unexpected"):
        validate_card(dict(CARD, name="someone"))


def test_card_draft(data):
    assert load_card_draft(data, "ch1-s002") is None
    (data / "ch1-s002").mkdir()
    (data / "ch1-s002" / "card-draft.json").write_text(
        json.dumps({"producer": "card-v1/m", "frame_times": [12.0, 20.5], "card": CARD}),
        encoding="utf-8",
    )
    d = load_card_draft(data, "ch1-s002")
    assert d.frame_times == (12.0, 20.5) and d.producer == "card-v1/m"
    assert d.card["recurring_people"][0]["label"] == "A"
    assert d.sha256 == canonical_sha(d.card)


def test_import_manifests(tmp_path, store):
    (tmp_path / "src.mkv").write_bytes(b"video")
    for scene, rows, extra in [
        ("ch1-s001", [("001", "273.000", "3.300"), ("089", "435.500", "0.500")], ""),
        (
            "ch1-s002",
            [("001", "779.333", "9.384"), ("008", "839.400", "2.183")],
            "event e01_007_001 (in-engine)",
        ),
    ]:
        d = tmp_path / scene
        d.mkdir()
        lines = ["shot\tstart\tlength\tsha256\tfile"] + [f"{a}\t{b}\t{c}\tx\ty" for a, b, c in rows]
        (d / "manifest.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        if extra:
            (d / "source.txt").write_text(extra, encoding="utf-8")
    out = import_manifests(tmp_path, "ch1", "src.mkv", store)
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert out == tmp_path / "ch1" / "borders.json" and doc["producer"] == "manifest"
    s1, s2 = doc["scenes"]
    assert (s1["start"], s1["end"], s1["event"], s1["kind"]) == (273.0, 436.0, "", "evt")
    assert (s2["start"], s2["end"], s2["event"], s2["cuts"]) == (
        779.333,
        841.583,
        "e01_007_001",
        [839.4],
    )
    scenes = load_scenes(tmp_path)
    conf = store.effective("ch1-s002", "border.end")
    assert conf.kind == "confirm" and conf.value == 841.583 and conf.based_on == scenes[1].sha256
    assert len(store.history()) == 4


def test_import_without_store_records_nothing(tmp_path, store):
    (tmp_path / "src.mkv").write_bytes(b"video")
    d = tmp_path / "ch1-s001"
    d.mkdir()
    (d / "manifest.tsv").write_text("shot\tstart\tlength\n001\t1.000\t2.000\n", encoding="utf-8")
    import_manifests(tmp_path, "ch1", "src.mkv", None)
    assert store.history() == []


GOLDEN = Path(__file__).resolve().parents[2] / "segmenter" / "tests" / "golden" / "manifest.tsv"


def test_import_reads_a_segmenter_manifest(tmp_path):
    # ADR 0052: fleet-segment shots writes `shot piece start length file sha256`; the old importer reads only
    # start and length, so it must keep working on the new file
    (tmp_path / "src.mkv").write_bytes(b"video")
    d = tmp_path / "ch1-s001"
    d.mkdir()
    (d / "manifest.tsv").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
    doc = json.loads(import_manifests(tmp_path, "ch1", "src.mkv", None).read_text(encoding="utf-8"))
    (scene,) = doc["scenes"]
    assert (scene["scene"], scene["start"], scene["end"]) == ("ch1-s001", 10.0, 45.5)


def _leftover_row(store, data, as_="scene", sid="ch1-x001", start=25.0, end=30.0, based_on=None):
    from fleet_review.sources import load_scenes as _load

    sha = based_on or _load(data)[0].source_sha256
    return store.add(
        sid,
        "leftover",
        "set",
        {"chapter": "ch1", "as": as_, "start": start, "end": end, "source_sha256": sha},
        based_on=sha,
        producer="fleet-review",
    )


def test_a_live_scene_row_is_a_leftover_scene(data, store):
    from fleet_review.sources import border_sha

    _leftover_row(store, data)
    got = {s.scene: s for s in load_scenes(data, store)}["ch1-x001"]
    base = load_scenes(data)[0]
    assert (got.event, got.kind, got.confidence) == ("", "leftover", "high")
    assert (got.cuts, got.events, got.reasons) == ((), (), ())
    entry = {"scene": "ch1-x001", "event": "", "kind": "leftover", "start": 25.0, "end": 30.0}
    assert got.sha256 == border_sha(entry)
    assert got.producer == "fleet-review"
    assert (got.source, got.source_sha256) == (base.source, base.source_sha256)
    assert (got.start, got.end, got.chapter) == (25.0, 30.0, "ch1")


def test_leftover_scenes_sort_by_chapter_and_start(data, store):
    _leftover_row(store, data, sid="ch1-x001", start=25.0, end=30.0)
    ids = [s.scene for s in load_scenes(data, store)]
    assert ids == ["ch1-s001", "ch1-s002", "ch1-x001", "ch1-s003"]


def test_without_a_store_no_leftover_scene_loads(data, store):
    _leftover_row(store, data)
    assert "ch1-x001" not in [s.scene for s in load_scenes(data)]


def test_skip_revert_and_unknown_chapter_add_nothing(data, store):
    _leftover_row(store, data, as_="skip", sid="ch1-x001")
    r = _leftover_row(store, data, sid="ch1-x002", start=1.0, end=4.0)
    store.revert(r.id)
    store.add(
        "ch9-x001",
        "leftover",
        "set",
        {"chapter": "ch9", "as": "scene", "start": 1.0, "end": 4.0},
        based_on="x",
    )
    assert [s.scene for s in load_scenes(data, store)] == [s.scene for s in load_scenes(data)]


def test_a_borders_json_scene_with_the_same_id_wins(data, store):
    _leftover_row(store, data, sid="ch1-s003", start=1.0, end=4.0)
    got = {s.scene: s for s in load_scenes(data, store)}["ch1-s003"]
    assert got.kind == "evt" and (got.start, got.end) == (30.0, 50.0)


def test_a_leftover_scene_goes_stale_when_the_video_changes(data, store):
    from conftest import write_borders
    from fleet_review.state import scene_views

    _leftover_row(store, data)
    s = {x.scene: x for x in load_scenes(data, store)}["ch1-x001"]
    store.add("ch1-x001", "border.start", "confirm", 25.0, based_on=s.sha256)
    store.add("ch1-x001", "border.end", "confirm", 30.0, based_on=s.sha256)
    v = scene_views(load_scenes(data, store), store)["ch1-x001"]
    assert v.reviewed and not v.stale
    (data / "src.mkv").write_bytes(b"other bytes")
    write_borders(data, [])
    v = scene_views(load_scenes(data, store), store)["ch1-x001"]
    assert v.stale is True
