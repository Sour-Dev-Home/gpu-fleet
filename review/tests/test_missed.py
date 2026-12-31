"""Missed scenes found by their speech (ADR 0153): suggested on the leftover's page, applied with a click. Synthetic
ids and times only; missed.json is what fleet-segment writes."""

import json
import re

import pytest
from conftest import write_borders
from fleet_review import cli, lostlines, names, pass2review, pipeline_state
from fleet_review import leftovers as lv
from fleet_review.chapter import load_run
from fleet_review.runner import Runner
from fleet_review.sources import PLACE, apply_moved, canonical_sha, load_scenes
from fleet_review.state import scene_views
from test_bible import draft
from test_mod_cards import on_disk, reviewed
from test_names import write_table
from test_names_app import _client as names_client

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


# --- names.json reads the placed scenes (ADR 0153) ---


def named(data, store, *speakers, rows):
    """A names record and a script table, and the app that writes names.json from them."""
    write_table(data, rows)
    record = {"speakers": list(speakers), "shared_forms": []}
    names.save(data, store, record, {"action": "test"}, producer="test")
    return names_client(data, store)


def speaker(name, event, order):
    return {"speaker": name, "box": "???", "forms": [], "kind": "name",
            "known_from": {"event": event, "order": order}, "decided_by": "maintainer"}  # fmt: skip


def said(event, order, name):
    return {"scene": event, "order": order, "text": "Row on.", "speakerName": name}


def rewrite(client, store):
    body = {"based_on": canonical_sha(names.current(store)[0]), "action": "rewrite"}
    return client.post("/api/names", json=body)


def shown_from(data, name):
    view = json.loads((data / "ch1" / "names.json").read_text("utf-8"))
    return next(x["shown_from"] for x in view["speakers"] if x["speaker"] == name)


def place(store, data, scene_, event, start, end):
    """A place row as a click writes it, for orders no leftover can offer."""
    value = {"chapter": "ch1", "event": event, "kind": "evt", "start": start, "end": end,
             "was": None, "lines": [], "described": None}  # fmt: skip
    store.add(scene_, PLACE, "set", value, based_on=sha(data), producer="fleet-review")


def test_names_json_can_name_a_reveal_in_an_added_scene(client, data, store):
    setup(data, sighting("e01_099_001"))
    assert apply(client, data, store, event="e01_099_001").status_code == 200
    app = named(data, store, speaker("Pell", "e01_099_001", 99),
                rows=[said("e01_099_001", 99, "Pell")])  # fmt: skip
    assert rewrite(app, store).json()["views"] == {"ch1": "written"}
    assert shown_from(data, "Pell") == {"scene": "ch1-m001", "order": 99}
    # and the names page agrees with what it wrote
    assert "out of date" not in app.get("/names").text


def test_a_name_from_an_earlier_chapter_is_known_from_the_scene_a_move_put_first(data, store):
    setup(data, scenes=[scene("ch1-s001", "e01_006_001", 100.0, 120.0), *SCENES[1:]])
    place(store, data, S, EVENT, 40.0, 75.0)
    app = named(data, store, speaker("Pell", "e00_001_001", 1),
                rows=[said("e00_001_001", 1, "Pell"), said(EVENT, 1, "Pell")])  # fmt: skip
    assert rewrite(app, store).status_code == 200
    assert shown_from(data, "Pell") == {"scene": S, "order": 0}
    assert "out of date" not in app.get("/names").text


def test_names_json_is_unchanged_in_a_chapter_with_no_moves_or_drops(data, store):
    setup(data)
    app = named(data, store, speaker("Pell", EVENT, 1), rows=[said(EVENT, 1, "Pell")])
    names.mirror(data, store, data / "table", load_scenes(data))
    before = (data / "ch1" / "names.json").read_bytes()
    (data / "ch1" / "names.json").unlink()
    assert rewrite(app, store).status_code == 200
    assert (data / "ch1" / "names.json").read_bytes() == before


# --- Undo of a move is exact (ADR 0153) ---


def history_buttons(client, scene_=S):
    """{target: revert id} for each Revert button History offers."""
    out = {}
    for section in client.get(f"/history/{scene_}").text.split("data-target='")[1:]:
        for found in re.findall(r"data-revert='(\d+)'", section):
            out[section.split("'", 1)[0]] = int(found)
    return out


def take_back(client, r, path):
    """The move undone, by the toast's Undo or by History's Revert. The place row's revert id."""
    if path == "history":
        ids = [history_buttons(client)["scene.place"]]
    else:
        ids = list(reversed(r.json()["recorded"]))
    for i in ids:
        got = client.post(f"/api/correction/{i}/revert")
        assert got.status_code == 200, got.text
    return got.json()["recorded"][0]


def restore(client, revert_id):
    got = client.post(f"/api/correction/{revert_id}/undo")
    assert got.status_code == 200, got.text


def drop_(client, on=True):
    assert client.post(f"/api/scene/{S}/drop", json={"on": on}).status_code == 200


def confirm_(client, scene_=S):
    r = client.post(f"/api/scene/{scene_}/borders", json={"action": "confirm"})
    assert r.status_code == 200


both = pytest.mark.parametrize("path", ["toast", "history"])


def test_history_offers_one_revert_for_a_move(client, data, store):
    setup(data)
    apply(client, data, store)
    assert list(history_buttons(client)) == ["scene.place"]


@both
def test_confirm_move_revert_keeps_the_earlier_approval(client, data, store, path):
    setup(data)
    confirm_(client)
    before = snapshot(client)
    r = apply(client, data, store)
    moved = snapshot(client)
    revert_id = take_back(client, r, path)
    assert snapshot(client) == before
    assert not (data / "ch1" / "lines.moved.json").exists()
    restore(client, revert_id)
    assert snapshot(client) == moved


@both
def test_a_drop_holds_when_the_revert_of_an_earlier_move_is_undone(client, data, store, path):
    setup(data)
    r = apply(client, data, store)
    drop_(client)
    dropped = snapshot(client)
    restore(client, take_back(client, r, path))
    assert S not in shown(data, store)[1]
    assert snapshot(client) == dropped
    drop_(client, on=False)
    v = shown(data, store)[1][S]
    assert (v.start.value, v.end.value, v.reviewed, v.stale) == (40.0, 75.0, True, False)


@both
def test_reverting_the_second_of_two_moves_gives_the_first(client, data, store, path):
    setup(data)
    # the first move is trimmed to hold none of its lines, so the scene is offered a second time
    assert apply(client, data, store, start=40, end=41.5).status_code == 200
    first = snapshot(client)
    r = apply(client, data, store, at=1)
    assert r.status_code == 200, r.text
    second = snapshot(client)
    revert_id = take_back(client, r, path)
    assert snapshot(client) == first
    restore(client, revert_id)
    assert snapshot(client) == second


@both
def test_drop_bring_back_at_a_new_place_then_revert_drops_it_again(client, data, store, path):
    setup(data)
    confirm_(client)
    drop_(client)
    dropped = snapshot(client)
    r = apply(client, data, store)
    back = snapshot(client)
    revert_id = take_back(client, r, path)
    assert snapshot(client) == dropped
    restore(client, revert_id)
    assert snapshot(client) == back


def test_a_save_made_after_a_move_survives_revert_and_its_undo(client, data, store):
    setup(data)
    r = apply(client, data, store)
    body = {"action": "save", "start": 41, "end": 70}
    assert client.post(f"/api/scene/{S}/borders", json=body).status_code == 200
    saved = snapshot(client)
    restore(client, take_back(client, r, "history"))
    assert snapshot(client) == saved


# --- a pass2.json made at another place (ADR 0153) ---


def describe(data, store, **extra):
    """A new pass2.json for the scene, reviewed."""
    reviewed(data, store)
    path = data / S / "pass2.json"
    doc = json.loads(path.read_text("utf-8")) | extra
    path.write_text(json.dumps(doc), encoding="utf-8")
    _, got = pass2review.load_v2(data / S)
    texts = [{k: e[k] for k in ("id", "brief", "full")} for e in doc["entries"]]
    store.add(S, pass2review.TEXTS, "confirm", {"entries": texts}, based_on=got)
    marks = {"box:demo_002:3": {"model": "detail", "confirmed": "essential"}}
    store.add(S, pass2review.IMPORTANCE_T, "set",
              {"model": doc["model"], "prompt_version": doc["prompt_version"], "entries": marks},
              based_on=got)  # fmt: skip
    return path


def card_facts(data, store):
    got = pipeline_state.facts(data, "ch1", store, Runner(data, env={}), lambda s: False)
    done = {k: {i["scene"]: i["done"] for i in got[k].items}[S] for k in ("pass2", "export")}
    return done, got["export"].note or ""


def export_(data, capsys):
    capsys.readouterr()
    assert cli.main(["export", "--data", str(data)]) == 0
    return capsys.readouterr().out


def ready(client, data, store, **extra):
    setup(data)
    confirm_(client, "ch1-s001")
    confirm_(client)
    return describe(data, store, **extra)


def test_a_moved_written_scene_is_to_be_written_again_and_says_why(client, data, store, capsys):
    ready(client, data, store)
    export_(data, capsys)
    assert card_facts(data, store)[0] == {"pass2": 1, "export": 1}
    apply(client, data, store)
    done, note = card_facts(data, store)
    assert done == {"pass2": 0, "export": 0}
    assert f"{S}: it was described at its old place" in note


def test_a_moved_hand_made_scene_is_not_to_be_written_but_is_held_back(client, data, store, capsys):
    path = ready(client, data, store, producer="hand")
    before = path.read_bytes()
    apply(client, data, store)
    done, note = card_facts(data, store)
    assert done == {"pass2": 1, "export": 0}
    assert f"{S}: it was described at its old place" in note
    assert "described at its old place" in export_(data, capsys)
    assert on_disk(data) == [] and path.read_bytes() == before


@both
def test_a_card_described_at_a_reverted_place_is_not_exported(client, data, store, capsys, path):
    ready(client, data, store)
    r = apply(client, data, store)
    describe(data, store, model="m:2")
    export_(data, capsys)
    assert on_disk(data) == [EVENT]
    revert_id = take_back(client, r, path)
    assert "described at its old place" in export_(data, capsys)
    assert on_disk(data) == []
    assert card_facts(data, store)[0] == {"pass2": 0, "export": 0}
    restore(client, revert_id)  # moved again: it was made there
    export_(data, capsys)
    assert on_disk(data) == [EVENT]


@both
def test_a_move_taken_back_before_a_new_description_holds_nothing(
    client, data, store, capsys, path
):
    ready(client, data, store)
    take_back(client, apply(client, data, store), path)
    assert "described at its old place" not in export_(data, capsys)
    assert on_disk(data) == [EVENT]


# --- moved lines and the mirror (ADR 0153) ---


def moved_mirror(data, scene_, event=EVENT):
    doc = {"events": {event: {"scene": scene_, "lines": heard(42.0)}}}
    (data / "ch1" / "lines.moved.json").write_text(json.dumps(doc), encoding="utf-8")


def placed_in(data):
    return [x["scene"] for x in apply_moved(data / "ch1", OLD) if x["t"] == 42.0]


def test_a_moved_line_s_scene_id_counts_only_for_its_own_event(data):
    setup(data)
    moved_mirror(data, "ch1-s001")  # another event's scene now
    assert placed_in(data) == [S]
    moved_mirror(data, "ch1-s001", "e01_099_001")  # and no scene holds the event
    assert placed_in(data) == []
    moved_mirror(data, "ch1-m001", "e01_099_001")  # an added scene is not in borders.json
    assert placed_in(data) == ["ch1-m001"]


@pytest.mark.parametrize("damage", ["{not json", "[]", '{"events": {"e01_007_001": 1}}'])
def test_a_damaged_mirror_is_rebuilt_from_the_log(client, data, store, damage):
    setup(data)
    apply(client, data, store)
    path = data / "ch1" / "lines.moved.json"
    good = path.read_bytes()
    draft(data / "ch1")
    for url in ("/api/chapter/ch1", "/chapter/ch1/bible"):
        path.write_text(damage, encoding="utf-8")
        assert client.get(url).status_code == 200, url
        assert path.read_bytes() == good


def test_two_overlapping_offers_split_between_their_strong_lines(client, data, store):
    first = sighting(end=100.0)
    second = sighting("e01_099_001", 60.0, 150.0, heard(75.0, 110.0, 140.0), of=3)
    setup(data, first, second)
    html = page(client, data, store)
    assert "data-start='40.000' data-end='72.000'" in html
    assert "data-start='72.000' data-end='150.000'" in html
