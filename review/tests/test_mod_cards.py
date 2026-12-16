"""The mod's version of a scene card (ADR 0113): its file name, its entry types, and when there is none."""

import json

import pytest
from fleet_review import cli, export, pipeline_state
from fleet_review.runner import Runner
from test_pass2review import DOC

MOVIE = {"schema": "scene-card-v2", "scene": "ch1-s001", "kind": "movie", "firstLineAt": 2.0, "entries": [
    {"id": "card", "type": "card", "seq": 1, "brief": "A yard."},
    {"id": "silent:1", "type": "silent", "seq": 2, "at": 4.5, "brief": "A gate opens."},
    {"id": "recap", "type": "recap", "seq": 3, "brief": "They left."}]}  # fmt: skip


def test_a_movie_s_moments_are_cues_under_the_game_s_name():
    got = export.mod_card(MOVIE, "demo_001")
    assert got["scene"] == "demo_001" and got["schema"] == "scene-card-v2"
    assert [e["type"] for e in got["entries"]] == ["card", "cue", "recap"]
    assert got["entries"][1] == {**MOVIE["entries"][1], "type": "cue"}
    assert MOVIE["entries"][1]["type"] == "silent"  # the review's own card is not changed


def test_an_in_engine_silent_entry_stays_silent():
    card = {
        **MOVIE,
        "kind": "evt",
        "entries": [{"id": "silent:1", "type": "silent", "offset": 1.0}],
    }
    assert export.mod_card(card, "demo_002")["entries"] == card["entries"]


@pytest.mark.parametrize("event", ["", "../evil", "a/b", "a b", "Demo_001"])
def test_a_name_that_is_not_a_game_file_gets_no_card(tmp_path, event):
    good, bad = export.mod_cards(tmp_path, {"s": MOVIE}, {"s": ("ch1", event)})
    assert good == {} and bad == {"s": "no game event name"}


def test_two_scenes_of_one_event_get_no_card(tmp_path):
    where = {"a": ("ch1", "demo_001"), "b": ("ch1", "demo_001"), "c": ("ch1", "demo_002")}
    good, bad = export.mod_cards(tmp_path, {"a": MOVIE, "b": "pass 2 not reviewed", "c": MOVIE}, where)  # fmt: skip
    assert list(good) == ["c"]  # b has no card yet, but would overwrite a's once it does
    assert bad == {"a": "demo_001 is also the event of b"}


def reviewed(data, store):
    from fleet_review import pass2review as pr

    d = data / "ch1-s002"
    d.mkdir(exist_ok=True)
    (d / "pass2.json").write_text(json.dumps(DOC), encoding="utf-8")
    _, sha = pr.load_v2(d)
    texts = [{k: e[k] for k in ("id", "brief", "full")} for e in DOC["entries"]]
    store.add("ch1-s002", pr.TEXTS, "confirm", {"entries": texts}, based_on=sha)
    marks = {"box:demo_002:3": {"model": "detail", "confirmed": "essential"}}
    store.add("ch1-s002", pr.IMPORTANCE_T, "set",
              {"model": "m:1", "prompt_version": "pass2-v2", "entries": marks}, based_on=sha)  # fmt: skip


def test_export_writes_the_mod_s_folder_and_the_step_waits_for_it(data, store, capsys):
    reviewed(data, store)

    def done():
        facts = pipeline_state.facts(data, "ch1", store, Runner(data, env={}), lambda s: False)
        return {i["scene"]: i["done"] for i in facts["export"].items}["ch1-s002"]

    assert cli.main(["export", "--data", str(data)]) == 0
    out = data / "ch1" / "scene-cards" / "e01_007_001" / "scene-card.json"
    card = json.loads(out.read_text(encoding="utf-8"))
    assert card["scene"] == "e01_007_001" and card["entries"][0]["brief"]
    own = json.loads((data / "ch1-s002" / "scene-card.json").read_text(encoding="utf-8"))
    assert own["scene"] == "ch1-s002"
    said = capsys.readouterr().out
    assert "1 scene card(s)" in said and str(out.parent.parent) in said
    assert done() == 1
    out.unlink()  # a chapter exported before ADR 0113 has no such file
    assert done() == 0


def test_the_export_step_says_why_the_mod_gets_no_card(data, store, monkeypatch):
    reviewed(data, store)
    monkeypatch.setattr(export, "_EVENT", export.re.compile("none"))
    got = pipeline_state.facts(data, "ch1", store, Runner(data, env={}), lambda s: False)["export"]
    assert got.note == "No card for the mod: ch1-s002: no game event name."
    assert not got.complete
