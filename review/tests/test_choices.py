import json

import pytest
from fleet_review import choices
from fleet_review.export import export


def test_marks_accumulate_per_scene_and_export_writes_choices_json(store, tmp_path):
    choices.set_mark(store, "ch1", "ch1-s002", "demo_002", ["demo_002:5"], none=False)
    choices.set_mark(store, "ch1", "ch1-s003", "demo_003", [], none=True)
    m = choices.marks(store, "ch1")
    assert m == {
        "ch1-s002": {"keys": ["demo_002:5"], "none": False},
        "ch1-s003": {"keys": [], "none": True},
    }
    out = choices.write_choices(tmp_path, "ch1", m)
    assert json.loads(out.read_text(encoding="utf-8")) == {"chapter": "ch1", "scenes": m}


def test_nothing_marked_writes_nothing(tmp_path):
    assert choices.write_choices(tmp_path, "ch1", {}) is None
    assert not (tmp_path / "choices.json").exists()


@pytest.mark.parametrize(
    "keys, none",
    [
        (["demo_009:5"], False),
        (["demo_002:5"], True),
        (["demo_002:x"], False),
        (["demo_002:"], False),
    ],
)
def test_a_mark_is_keys_of_the_scenes_event_or_none_never_both(store, keys, none):
    with pytest.raises(ValueError):
        choices.set_mark(store, "ch1", "ch1-s002", "demo_002", keys, none=none)


def test_no_keys_and_not_none_clears_the_scene_back_to_unmarked(store, tmp_path):
    choices.set_mark(store, "ch1", "ch1-s002", "demo_002", ["demo_002:5"], none=False)
    choices.set_mark(store, "ch1", "ch1-s003", "demo_003", [], none=True)
    choices.set_mark(store, "ch1", "ch1-s002", "demo_002", [], none=False)
    assert choices.marks(store, "ch1") == {"ch1-s003": {"keys": [], "none": True}}


def test_clearing_over_the_route_and_export_drops_the_scene_from_choices_json(client, store, data):
    url = "/api/chapter/ch1/choices"
    client.post(url, json={"scene": "ch1-s002", "keys": [], "none": True})
    client.post(url, json={"scene": "ch1-s003", "keys": [], "none": True})
    assert (
        client.post(url, json={"scene": "ch1-s002", "keys": [], "none": False}).status_code == 200
    )
    assert "ch1-s002" not in choices.marks(store, "ch1")
    export(data, store)
    doc = json.loads((data / "ch1" / "choices.json").read_text(encoding="utf-8"))
    assert list(doc["scenes"]) == ["ch1-s003"]
    client.post(url, json={"scene": "ch1-s003", "keys": [], "none": False})
    export(data, store)
    assert not (data / "ch1" / "choices.json").exists()  # nothing marked: no stale file for pass 2


def test_the_payload_lists_every_scene_with_its_current_mark(client):
    client.post("/api/chapter/ch1/choices", json={"scene": "ch1-s002", "keys": [], "none": True})
    got = client.get("/api/chapter/ch1").json()["choices"]
    assert got == {
        "ch1-s001": {"keys": [], "none": False},
        "ch1-s002": {"keys": [], "none": True},
        "ch1-s003": {"keys": [], "none": False},
    }


def test_an_unplaced_typed_key_round_trips_into_choices_json(client, store, data):
    # e01_007_001:99 is an unvoiced table line: it is in no lines.json, so it has no dot on the chapter view
    body = {"scene": "ch1-s002", "keys": ["e01_007_001:99"], "none": False}
    assert client.post("/api/chapter/ch1/choices", json=body).status_code == 200
    assert choices.marks(store, "ch1")["ch1-s002"]["keys"] == ["e01_007_001:99"]
    assert client.get("/api/chapter/ch1").json()["choices"]["ch1-s002"]["keys"] == [
        "e01_007_001:99"
    ]
    export(data, store)
    doc = json.loads((data / "ch1" / "choices.json").read_text(encoding="utf-8"))
    assert doc["scenes"]["ch1-s002"] == {"keys": ["e01_007_001:99"], "none": False}


def test_the_route_records_a_mark(client, store):
    r = client.post(
        "/api/chapter/ch1/choices", json={"scene": "ch1-s002", "keys": [], "none": True}
    )
    assert r.status_code == 200 and choices.marks(store, "ch1")["ch1-s002"]["none"] is True


@pytest.mark.parametrize(
    "body",
    [
        {"scene": "ch1-s002", "keys": "e01_007_001:5", "none": False},
        {"scene": "ch1-s002", "keys": [5], "none": False},
        {"scene": "ch1-s002", "keys": [], "none": "yes"},
        {"scene": ["ch1-s002"], "keys": [], "none": True},
        {"scene": "ch1-s002", "keys": ["e01_009_001:5"], "none": False},
        {"scene": "ch1-s002", "keys": ["e01_007_001:5"], "none": True},
    ],
)
def test_the_route_answers_400_to_a_bad_body_never_500(client, body):
    assert client.post("/api/chapter/ch1/choices", json=body).status_code == 400


def test_the_route_404s_a_scene_outside_the_chapter(client):
    r = client.post("/api/chapter/ch1/choices", json={"scene": "nope", "keys": [], "none": True})
    assert r.status_code == 404


def test_a_malformed_stored_mark_is_ignored_not_a_500(client, store):
    store.add("ch1", choices.TARGET, "set", ["not", "a", "dict"])
    assert choices.marks(store, "ch1") == {}
    r = client.post(
        "/api/chapter/ch1/choices", json={"scene": "ch1-s002", "keys": [], "none": True}
    )
    assert r.status_code == 200
