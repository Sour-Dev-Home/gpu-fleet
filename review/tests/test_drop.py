"""Don't describe (ADR 0150): a dropped scene is a correction row. Synthetic scenes only."""

import json

from conftest import SCENES, write_borders
from fleet_review import cli, names, pipeline_state
from fleet_review import leftovers as lv
from fleet_review.runner import Runner
from fleet_review.sources import load_scenes
from fleet_review.state import scene_views
from test_mod_cards import EVENT, on_disk, reviewed

S = "ch1-s002"


def drop(client, scene=S, on=True):
    return client.post(f"/api/scene/{scene}/drop", json={"on": on})


def undo(client, r):
    for i in reversed(r.json()["recorded"]):
        assert client.post(f"/api/correction/{i}/revert").status_code == 200


def confirm(client, scene):
    assert client.post(f"/api/scene/{scene}/borders", json={"action": "confirm"}).status_code == 200


def found(data, store):
    scenes = load_scenes(data, store)
    return lv.find("ch1", scenes, scene_views(scenes, store), store)


def export(data):
    assert cli.main(["export", "--data", str(data)]) == 0
    return json.loads((data / "ch1" / "borders.confirmed.json").read_text(encoding="utf-8"))


def snapshot(client):
    return client.get("/api/queue").json(), client.get("/api/chapter/ch1").json()


def facts(data, store):
    return pipeline_state.facts(data, "ch1", store, Runner(data, env={}), lambda s: False)


def test_a_dropped_scene_leaves_the_queue_and_undo_restores_it_exactly(client, data, store):
    confirm(client, "ch1-s001")
    assert (
        client.post(
            f"/api/scene/{S}/borders", json={"action": "save", "start": 11, "end": 29}
        ).status_code
        == 200
    )
    before = snapshot(client)
    borders = (data / "ch1" / "borders.json").read_bytes()
    r = drop(client)
    assert r.status_code == 200 and r.json()["said"] == f"{S} won't be described."
    queue, chapter = snapshot(client)
    assert S not in [i["scene"] for i in queue]
    assert [s["scene"] for s in chapter["scenes"]] == ["ch1-s001", "ch1-s003"]
    assert [(s["id"], s["start"], s["end"]) for s in chapter["skipped"]] == [(S, 11.0, 29.0)]
    assert (data / "ch1" / "borders.json").read_bytes() == borders
    undo(client, r)
    assert snapshot(client) == before


def test_export_leaves_a_dropped_scene_out_and_undo_brings_it_back(client, data, store):
    for s in SCENES:
        confirm(client, s["scene"])
    before = export(data)
    r = drop(client)
    after = export(data)
    assert [s["scene"] for s in after["scenes"]] == ["ch1-s001", "ch1-s003"]
    assert after["dropped"] == [{"id": S, "start": 10.0, "end": 30.0}]
    undo(client, r)
    assert export(data) == before


def test_export_removes_a_dropped_scene_s_cards(client, data, store):
    reviewed(data, store)
    confirm(client, S)
    export(data)
    assert on_disk(data) == [EVENT]
    drop(client)
    export_step = facts(data, store)["export"]
    assert EVENT in export_step.note and not export_step.complete
    export(data)
    assert on_disk(data) == [] and not (data / S / "scene-card.json").exists()


def test_a_dropped_scene_s_time_is_skipped_not_a_leftover(client, data, store):
    store.add(S, "border.end", "set", 25.0, based_on=load_scenes(data)[1].sha256)
    assert [(x.start, x.end) for x in found(data, store)] == [(25.0, 30.0)]
    assert drop(client).status_code == 200
    assert [(x.start, x.end) for x in found(data, store)] == [(25.0, 30.0)]
    scenes = load_scenes(data, store)
    assert lv.coverage("ch1", scenes, scene_views(scenes, store), store) == 90


def test_dropping_the_last_scene_keeps_the_gap_before_it(client, data, store):
    store.add(S, "border.end", "set", 25.0, based_on=load_scenes(data)[1].sha256)
    assert drop(client, "ch1-s003").status_code == 200
    assert [(x.start, x.end) for x in found(data, store)] == [(25.0, 30.0)]


def test_the_pipeline_counts_leave_a_dropped_scene_out(client, data, store):
    for s in SCENES:
        confirm(client, s["scene"])
    drop(client)
    got = facts(data, store)
    assert got["scenes"].total == 2 and got["borders"].total == 2
    for step in ("pass1", "describe", "pass2", "review", "export"):
        assert S not in [i["scene"] for i in got[step].items], step


def test_a_confirmed_neighbour_stays_confirmed_and_loses_its_conflict(client, data, store):
    confirm(client, S)
    client.post("/api/scene/ch1-s003/borders", json={"action": "save", "start": 25, "end": 50})
    scenes = load_scenes(data, store)
    assert scene_views(scenes, store)[S].conflict
    drop(client, "ch1-s003")
    scenes = load_scenes(data, store)
    v = scene_views(scenes, store)[S]
    assert v.reviewed and not v.conflict and v.next is None


def test_the_scene_page_offers_dont_describe_left_of_looks_right(client):
    page = client.get(f"/scene/{S}").text
    assert page.index("Don&#x27;t describe") < page.index("Looks right")


def test_a_dropped_scene_s_page_says_not_described_and_offers_bring_back(client):
    drop(client)
    r = client.get(f"/scene/{S}")
    assert r.status_code == 200
    assert "not described" in r.text and "Bring back" in r.text
    assert "Looks right" not in r.text and "Save borders" not in r.text
    assert client.get(f"/scene/{S}/listen").status_code == 200
    assert client.get(f"/api/scene/{S}/listen").status_code == 200


def test_bring_back_and_its_undo(client, data, store):
    before = snapshot(client)
    drop(client)
    dropped = snapshot(client)
    r = drop(client, on=False)
    assert r.status_code == 200 and r.json()["said"] == f"{S} is back."
    assert snapshot(client) == before
    assert client.post(f"/api/correction/{r.json()['recorded'][0]}/undo").status_code == 200
    assert snapshot(client) == dropped


def test_a_second_tab_cannot_save_over_a_drop(client, data, store):
    assert drop(client).status_code == 200
    n = len(store.history())
    for url, body in (
        (f"/api/scene/{S}/borders", {"action": "confirm"}),
        (f"/api/scene/{S}/card", {"action": "accept"}),
        (f"/api/scene/{S}/pass2", {"action": "texts"}),
        (f"/api/scene/{S}/drop", {"on": True}),
    ):
        r = client.post(url, json=body)
        assert r.status_code == 409, url
        assert "not described" in r.json()["detail"], url
    assert len(store.history()) == n
    assert drop(client, on=False).status_code == 200
    assert drop(client, on=False).status_code == 409


def test_a_drop_needs_a_scene_and_a_boolean(client):
    assert drop(client, "ch1-s999").status_code == 404
    assert client.post(f"/api/scene/{S}/drop", json={"on": "yes"}).status_code == 400


def test_a_rerun_that_moves_the_scene_keeps_it_dropped(client, data, store):
    drop(client)
    moved = [dict(s) for s in SCENES]
    moved[1] |= {"start": 11.0, "end": 29.0}
    write_borders(data, moved)
    assert S not in [s.scene for s in load_scenes(data, store)]


def test_a_rerun_that_gives_the_id_to_another_event_does_not_drop_it(client, data, store):
    assert drop(client).status_code == 200
    other = [dict(s) for s in SCENES]
    other[1] |= {"event": "e01_099_001"}
    write_borders(data, other)
    assert S in [s.scene for s in load_scenes(data, store)]


def test_a_rerun_that_removes_the_scene_keeps_its_time_skipped(client, data, store):
    drop(client)
    write_borders(data, [SCENES[0], SCENES[2]])
    assert found(data, store) == []


def test_the_chapter_page_lists_dropped_scenes_in_a_closed_fold(client):
    assert "Not described" not in client.get("/chapter/ch1").text
    drop(client)
    page = client.get("/chapter/ch1").text
    assert "<summary>Not described (1)</summary>" in page and f"data-bring='{S}'" in page


def test_a_chapter_with_every_scene_dropped_still_offers_them_back(client):
    for s in SCENES:
        assert drop(client, s["scene"]).status_code == 200
    r = client.get("/chapter/ch1")
    assert r.status_code == 200 and "Not described (3)" in r.text
    assert client.get("/api/chapter/ch1").status_code == 200
    assert client.get("/").status_code == 200


def test_history_names_a_drop_in_words(client):
    drop(client)
    assert "Not described" in client.get(f"/history/{S}").text


def test_a_drop_leaves_the_reveals_names_json_holds_as_they_were(client, data, store):
    # the readers resolve a reveal in a dropped scene (test_pass2_dropped, test_drop_effects): no rewrite is due
    lines = [{"scene": S, "event": "e01_007_001", "order": 4, "t": 12.0, "end": 13.0, "score": 0.9}]
    (data / "ch1" / "lines.json").write_text(json.dumps({"lines": lines}), encoding="utf-8")
    rows = [
        {"scene": "e01_007_001", "order": 4, "text": "I am Tamsin.", "speakerName": "Tamsin"},
        {"scene": "e01_008_001", "order": 0, "text": "Hello.", "speakerName": "Tamsin"},
    ]
    record = {
        "speakers": [{"speaker": "Tamsin", "box": "???", "forms": [], "kind": "name",
                      "known_from": {"event": "e01_007_001", "order": 4}, "decided_by": "maintainer"}],
        "shared_forms": [],
    }  # fmt: skip

    def shown_from():
        scenes = load_scenes(data, store, keep_dropped=True)
        chapters = names.chapter_scenes(data, scenes)
        captured = {s.event: s.chapter for s in scenes}
        view = names.chapter_view(record, chapters["ch1"], rows, captured)
        return view.doc["speakers"][0]["shown_from"]

    assert shown_from() == {"scene": S, "order": 4}
    drop(client)
    assert shown_from() == {"scene": S, "order": 4}


def draft_bible(data):
    entity = {
        "id": "c1", "label": "a ferryman", "full": "An old man.", "speaker": "Ferryman",
        "appearances": [{"scene": S, "shots": [1]}], "first": {"scene": S, "shot": 1},
        "seen_suggestions": [{"scene": "ch1-s003", "shots": [1], "level": "likely"}],
    }  # fmt: skip
    doc = {"model": "m:1", "entities": [entity], "skipped": []}
    (data / "ch1" / "bible.draft.json").write_text(json.dumps(doc), encoding="utf-8")


def test_a_dropped_scene_asks_nothing_about_who_is_on_screen(client, data):
    draft_bible(data)

    def asked():
        return [i["scene"] for i in client.get("/api/queue").json() if "?open=" in (i["url"] or "")]

    assert asked() == ["ch1-s003"]
    drop(client, "ch1-s003")
    assert asked() == []
