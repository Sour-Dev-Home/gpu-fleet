"""Missed scenes found by their speech (ADR 0153): suggested on the leftover's page, applied with a click. Synthetic
ids and times only; missed.json is what fleet-segment writes."""

import json

from conftest import write_borders
from fleet_review import cli, lostlines
from fleet_review import leftovers as lv
from fleet_review.chapter import load_run
from fleet_review.sources import load_scenes
from fleet_review.state import scene_views
from test_mod_cards import on_disk, reviewed

S = "ch1-s002"
EVENT = "e01_007_001"


def scene(name, event, start, end):
    return {"scene": name, "event": event, "kind": "evt", "start": start, "end": end,
            "confidence": "high", "reasons": [], "cuts": [], "events": []}  # fmt: skip


# ch1-s002 is listed at 3:20; its lines are heard from 0:42. Leftovers: 0:20-3:20 and 3:50-5:00.
SCENES = [
    scene("ch1-s001", "e01_006_001", 0.0, 20.0),
    scene(S, EVENT, 200.0, 230.0),
    scene("ch1-s003", "e01_008_001", 300.0, 320.0),
]


def heard(*times, score=0.9):
    return [{"order": i, "t": t, "end": t + 3.0, "score": score} for i, t in enumerate(times, 1)]


def sighting(event=EVENT, start=40.0, end=75.0, lines=None, of=5):
    lines = heard(42.0, 50.0, 58.0, 66.0) if lines is None else lines
    return {"event": event, "kind": "evt", "of": of, "start": start, "end": end, "lines": lines}


def sha(data):
    return json.loads((data / "ch1" / "borders.json").read_text("utf-8"))["source_sha256"]


def write_missed(data, *sightings, source=None):
    doc = {"chapter": "ch1", "source_sha256": source or sha(data), "sightings": list(sightings)}
    (data / "ch1" / "missed.json").write_text(json.dumps(doc), encoding="utf-8")


def write_lines(data, *lines):
    doc = {"chapter": "ch1", "lines": [dict(x) for x in lines]}
    (data / "ch1" / "lines.json").write_text(json.dumps(doc), encoding="utf-8")


def line(scene_, event, order, t, score=0.9):
    return {"scene": scene_, "event": event, "order": order, "t": t, "end": t + 3.0, "score": score}


OLD = [line("ch1-s001", "e01_006_001", 1, 5.0), line(S, EVENT, 1, 205.0, 0.5),
       line(S, EVENT, 2, 210.0, 0.5)]  # fmt: skip


def setup(data, *sightings, scenes=SCENES, lines=OLD):
    write_borders(data, scenes)
    write_lines(data, *lines)
    write_missed(data, *(sightings or [sighting()]))


def shown(data, store):
    scenes = load_scenes(data, store)
    return scenes, scene_views(scenes, store)


def gaps(data, store):
    scenes, views = shown(data, store)
    return lv.find("ch1", scenes, views, store)


def page(client, data, store, at=0):
    return client.get(gaps(data, store)[at].url).text


def payload(client):
    return client.get("/api/chapter/ch1").json()


def apply(client, data, store, event=EVENT, at=0, **body):
    url = f"/api{gaps(data, store)[at].url}"
    return client.post(url, json={"action": "found", "event": event, **body})


def undo(client, r):
    for i in reversed(r.json()["recorded"]):
        assert client.post(f"/api/correction/{i}/revert").status_code == 200


def snapshot(client):
    return client.get("/api/queue").json(), payload(client)


def test_an_event_out_of_story_order_is_suggested(client, data, store):
    setup(data)
    html = page(client, data, store)
    assert (
        f"<b>{S} is heard here</b>0:40 to 1:15. 4 of its 5 lines match. It is listed at 3:20."
        in html
    )
    assert f">Move {S} here</button>" in html
    assert "data-start='40.000' data-end='75.000'" in html  # the sliders are already set
    assert html.count("class='btn p'") == 1
    chapter = client.get("/chapter/ch1").text
    assert f"<a href='{gaps(data, store)[0].url}'>1 found in a leftover</a>" in chapter
    assert [x.get("heard") for x in payload(client)["leftovers"]] == [[S], None]


def test_two_matching_lines_are_not_suggested(client, data, store):
    setup(data, sighting(lines=heard(42.0, 50.0)))
    assert "is heard here" not in page(client, data, store)
    assert "found in a leftover" not in client.get("/chapter/ch1").text


def test_weak_lines_and_lines_a_scene_covers_do_not_count(client, data, store):
    weak = heard(42.0, 50.0) + [{"order": 3, "t": 58.0, "end": 61.0, "score": 0.7}]
    covered = sighting(event="e01_099_001", start=5.0, end=40.0, lines=heard(8.0, 15.0, 24.0, 30.0))
    setup(data, sighting(lines=weak), covered)
    assert "is heard here" not in page(client, data, store)


def test_a_well_placed_scene_is_never_suggested_elsewhere(client, data, store):
    mine = [line(S, EVENT, i, t) for i, t in enumerate((202.0, 208.0, 214.0), 1)]
    setup(data, lines=mine)
    assert "is heard here" not in page(client, data, store)


def test_a_scene_heard_inside_itself_is_well_placed_without_lines_json(client, data, store):
    at_home = sighting(start=200.0, end=230.0, lines=heard(202.0, 208.0, 214.0))
    setup(data, sighting(), at_home, lines=[])
    assert "is heard here" not in page(client, data, store)


def test_a_suggestion_stops_at_a_confirmed_neighbour(client, data, store):
    setup(data, sighting(start=15.0))
    assert client.post("/api/scene/ch1-s001/borders", json={"action": "confirm"}).status_code == 200
    assert "data-start='20.000' data-end='75.000'" in page(client, data, store)


def test_a_leftover_holding_two_missed_scenes_offers_both_with_one_primary(client, data, store):
    second = sighting("e01_099_001", 120.0, 150.0, heard(122.0, 130.0, 138.0), of=3)
    setup(data, second, sighting())
    html = page(client, data, store)
    assert html.index(f"{S} is heard here") < html.index("e01_099_001 is heard here")
    assert html.count("class='btn p'") == 1 and ">Add it here</button>" in html
    assert "2 found in a leftover" in client.get("/chapter/ch1").text
    assert payload(client)["leftovers"][0]["heard"] == [S, "e01_099_001"]
    assert apply(client, data, store).status_code == 200
    assert "e01_099_001 is heard here" in page(client, data, store, at=1)


def test_a_scene_heard_across_two_leftovers_is_offered_where_most_of_it_is(client, data, store):
    scenes = [*SCENES[:1], scene("ch1-s004", "e01_009_001", 56.0, 57.0), *SCENES[1:]]
    setup(data, sighting(lines=heard(42.0, 50.0, 58.0, 66.0, 70.0)), scenes=scenes)
    assert "is heard here" not in page(client, data, store, at=0)
    html = page(client, data, store, at=1)
    assert "3 of its 5 lines match" in html and "data-start='57.000' data-end='75.000'" in html


def test_move_it_here_moves_the_scene_and_replaces_its_line_times(client, data, store):
    setup(data)
    files = [(data / "ch1" / n).read_bytes() for n in ("lines.json", "borders.json")]
    r = apply(client, data, store)
    assert r.status_code == 200 and r.json()["said"] == f"{S} moved to 0:40."
    _, views = shown(data, store)
    v = views[S]
    assert (v.start.value, v.end.value, v.reviewed, v.stale) == (40.0, 75.0, True, False)
    assert v.borders.event == EVENT
    for got in (load_run(data / "ch1", sha(data)).lines, payload(client)["lines"]):
        assert [(x["order"], x["t"]) for x in got if x["event"] == EVENT] == [
            (1, 42.0), (2, 50.0), (3, 58.0), (4, 66.0)]  # fmt: skip
        assert {x["scene"] for x in got if x["event"] == EVENT} == {S}
        assert [x["t"] for x in got if x["scene"] == "ch1-s001"] == [5.0]
    strong = lostlines.strong_lines(data / "ch1")
    assert [x["t"] for x in strong if x["scene"] == S] == [42.0, 50.0, 58.0, 66.0]
    assert [(data / "ch1" / n).read_bytes() for n in ("lines.json", "borders.json")] == files
    # the old time is in no scene now
    assert [(x.start, x.end) for x in gaps(data, store)] == [(20.0, 40.0), (75.0, 300.0)]
    assert "is heard here" not in page(client, data, store, at=1)


def test_the_sliders_trim_what_is_moved(client, data, store):
    setup(data)
    assert apply(client, data, store, start=41, end=72.5).status_code == 200
    v = shown(data, store)[1][S]
    assert (v.start.value, v.end.value) == (41.0, 72.5)


def test_a_move_outside_the_leftover_or_of_a_gone_suggestion_is_refused(client, data, store):
    setup(data)
    assert apply(client, data, store, start=10, end=75).status_code == 400
    assert apply(client, data, store, event="e01_099_001").status_code == 409
    assert store.history() == []


def test_undo_restores_the_state_before_the_move_exactly(client, data, store):
    setup(data)
    assert client.post(f"/api/scene/{S}/borders",
                       json={"action": "save", "start": 201, "end": 229}).status_code == 200  # fmt: skip
    before = snapshot(client)
    undo(client, apply(client, data, store))
    assert snapshot(client) == before
    assert not (data / "ch1" / "lines.moved.json").exists()


def test_a_segmenter_re_run_does_not_undo_a_move(client, data, store):
    setup(data)
    assert apply(client, data, store).status_code == 200
    again = [dict(s, start=s["start"] + 1, end=s["end"] + 1) for s in SCENES]
    write_borders(data, again)
    write_lines(data, *OLD)
    v = shown(data, store)[1][S]
    assert (v.start.value, v.end.value, v.reviewed, v.stale) == (40.0, 75.0, True, False)
    assert next(x["t"] for x in load_run(data / "ch1", sha(data)).lines if x["scene"] == S) == 42.0


def test_a_dropped_scene_is_offered_back_and_undo_drops_it_again(client, data, store):
    setup(data)
    assert client.post(f"/api/scene/{S}/drop", json={"on": True}).status_code == 200
    before = snapshot(client)
    html = page(client, data, store)
    assert f">Bring {S} back here</button>" in html and "It is marked as not described." in html
    r = apply(client, data, store)
    assert r.json()["said"] == f"{S} is back, at 0:40."
    v = shown(data, store)[1][S]
    assert (v.start.value, v.end.value, v.reviewed) == (40.0, 75.0, True)
    assert "Not described" not in client.get("/chapter/ch1").text
    undo(client, r)
    assert snapshot(client) == before
    assert S not in shown(data, store)[1]
    # and it can be dropped again after being brought back
    assert apply(client, data, store).status_code == 200
    assert client.post(f"/api/scene/{S}/drop", json={"on": True}).status_code == 200
    assert S not in shown(data, store)[1]


def test_an_event_with_no_scene_is_added_under_an_id_never_used(client, data, store):
    setup(data, sighting("e01_099_001"))
    assert ">Add it here</button>" in page(client, data, store)
    r = apply(client, data, store, event="e01_099_001")
    assert r.json()["said"] == "Added ch1-m001 at 0:40."
    v = shown(data, store)[1]["ch1-m001"]
    assert (v.borders.event, v.start.value, v.end.value, v.reviewed) == (
        "e01_099_001",
        40.0,
        75.0,
        True,
    )
    assert cli.main(["export", "--data", str(data)]) == 0
    confirmed = json.loads((data / "ch1" / "borders.confirmed.json").read_text("utf-8"))["scenes"]
    assert [(s["scene"], s["event"]) for s in confirmed] == [("ch1-m001", "e01_099_001")]
    undo(client, r)
    assert "ch1-m001" not in shown(data, store)[1]
    assert (
        apply(client, data, store, event="e01_099_001").json()["said"].startswith("Added ch1-m002 ")
    )


def test_export_keeps_back_a_card_described_at_the_old_place(client, data, store, capsys):
    setup(data)
    for name in ("ch1-s001", S):
        assert (
            client.post(f"/api/scene/{name}/borders", json={"action": "confirm"}).status_code == 200
        )
    reviewed(data, store)
    assert cli.main(["export", "--data", str(data)]) == 0
    assert on_disk(data) == [EVENT]
    r = apply(client, data, store)
    assert (
        r.json()["said"]
        == f"{S} moved to 0:40. It was described at its old place: describe it again."
    )
    capsys.readouterr()
    assert cli.main(["export", "--data", str(data)]) == 0
    assert "described at its old place" in capsys.readouterr().out
    assert on_disk(data) == []
    # described again (a new pass2.json): the old place no longer holds it back
    path = data / S / "pass2.json"
    again = json.loads(path.read_text("utf-8")) | {"model": "m:2"}
    path.write_text(json.dumps(again), encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["export", "--data", str(data)]) == 0
    assert "described at its old place" not in capsys.readouterr().out


def test_history_names_the_move(client, data, store):
    setup(data)
    assert apply(client, data, store).status_code == 200
    html = client.get(f"/history/{S}").text
    assert "Moved here" in html and "0:40.00" in html


def test_no_missed_file_or_a_damaged_or_old_one_suggests_nothing(client, data, store):
    setup(data)
    (data / "ch1" / "missed.json").unlink()
    assert "is heard here" not in page(client, data, store)
    (data / "ch1" / "missed.json").write_text("{not json", encoding="utf-8")
    assert "is heard here" not in page(client, data, store)
    write_missed(data, sighting(), source="0" * 64)  # another video's
    assert "is heard here" not in page(client, data, store)
    assert client.get("/chapter/ch1").status_code == 200
