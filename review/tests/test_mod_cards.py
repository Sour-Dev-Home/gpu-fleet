"""The mod's version of a scene card (ADR 0113): its file name, its entry types, and when there is none."""

import json
import shutil
from pathlib import Path

import pytest
from fleet_review import cli, export, pipeline_state
from fleet_review.runner import Runner
from test_cue_gate import checked
from test_pass2review import DOC

GOLDEN = Path(__file__).parent / "golden" / "pass2v2"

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
    good, bad = export.mod_cards(tmp_path, {"s": MOVIE}, {"s": ("ch1", event, "movie")})
    assert good == {} and bad == {"s": "no game event name"}


def test_two_scenes_of_one_event_get_no_card(tmp_path):
    where = {
        "a": ("ch1", "demo_001", "movie"),
        "b": ("ch1", "demo_001", "movie"),
        "c": ("ch1", "demo_002", "movie"),
    }
    (tmp_path / "ch1").mkdir()
    (tmp_path / "ch1" / "borders.confirmed.json").write_text(
        json.dumps({"scenes": [{"scene": "c", "start": 0.0}]}), encoding="utf-8"
    )
    checked(tmp_path, scene="c")  # a movie's card needs its cue check (ADR 0146)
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


EVENT = "e01_007_001"


def step(data, store):
    return pipeline_state.facts(data, "ch1", store, Runner(data, env={}), lambda s: False)["export"]


def scene_done(data, store):
    return {i["scene"]: i["done"] for i in step(data, store).items}["ch1-s002"]


def change_scene(data, **values):
    path = data / "ch1" / "borders.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    next(s for s in doc["scenes"] if s["scene"] == "ch1-s002").update(values)
    path.write_text(json.dumps(doc), encoding="utf-8")


def on_disk(data):
    return sorted(p.parent.name for p in data.glob("*/scene-cards/*/scene-card.json"))


def test_an_outdated_card_is_removed_and_holds_the_step_open(data, store, capsys):
    reviewed(data, store)
    old = data / "ch0" / "scene-cards" / "e00_001_001" / "scene-card.json"  # its chapter is gone
    old.parent.mkdir(parents=True)
    old.write_text("{}", encoding="utf-8")
    mine = data / "ch1" / "scene-cards" / "e09_009_009" / "scene-card.json"  # renamed since
    mine.parent.mkdir(parents=True)
    mine.write_text("{}", encoding="utf-8")
    before = step(data, store)
    assert before.total == len(before.items) + 1
    assert "e09_009_009" in before.note and "e00_001_001" not in before.note
    assert cli.main(["export", "--data", str(data)]) == 0
    assert on_disk(data) == [EVENT] and not mine.parent.exists()
    said = capsys.readouterr().out
    assert "removed an outdated card for the mod: ch1/scene-cards/e09_009_009" in said
    after = step(data, store)
    assert after.total == len(after.items) and after.note is None


def test_a_scene_that_loses_its_review_loses_its_card(data, store, capsys):
    reviewed(data, store)
    assert cli.main(["export", "--data", str(data)]) == 0
    assert on_disk(data) == [EVENT]
    path = data / "ch1-s002" / "pass2.json"
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert cli.main(["export", "--data", str(data)]) == 0
    assert on_disk(data) == []


def test_a_second_scene_of_the_event_takes_the_card_away(data, store, capsys):
    reviewed(data, store)
    assert cli.main(["export", "--data", str(data)]) == 0
    path = data / "ch1" / "borders.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    other = next(s for s in doc["scenes"] if s["scene"] != "ch1-s002")
    other["event"] = EVENT
    path.write_text(json.dumps(doc), encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["export", "--data", str(data)]) == 0
    assert on_disk(data) == []
    assert f"ch1-s002: no card for the mod: {EVENT} is also the event of" in capsys.readouterr().out


def test_the_step_reopens_when_either_file_differs(data, store):
    reviewed(data, store)
    assert cli.main(["export", "--data", str(data)]) == 0
    assert scene_done(data, store) == 1
    for path in (data / "ch1" / "scene-cards" / EVENT, data / "ch1-s002"):
        file = path / "scene-card.json"
        good = file.read_text(encoding="utf-8")
        file.write_text(json.dumps({**json.loads(good), "kind": "other"}), encoding="utf-8")
        assert scene_done(data, store) == 0
        file.write_text(good, encoding="utf-8")
    assert scene_done(data, store) == 1


def test_a_clash_with_another_chapter_is_seen(data, store):
    reviewed(data, store)
    doc = json.loads((data / "ch1" / "borders.json").read_text(encoding="utf-8"))
    one = next(s for s in doc["scenes"] if s["scene"] == "ch1-s002")
    (data / "ch9").mkdir()
    other = {**doc, "chapter": "ch9", "scenes": [{**one, "scene": "ch9-s001"}]}
    (data / "ch9" / "borders.json").write_text(json.dumps(other), encoding="utf-8")
    assert step(data, store).note == f"No card for the mod: ch1-s002: {EVENT} is also the event of ch9-s001."  # fmt: skip


def test_names_clash_whatever_their_case(tmp_path):
    where = {"a": ("ch1", "demo_001", "movie"), "b": ("ch1", "DEMO_001", "movie")}
    good, bad = export.mod_cards(tmp_path, {"a": MOVIE, "b": "pass 2 not reviewed"}, where)
    assert good == {} and bad == {"a": "demo_001 is also the event of b"}


@pytest.mark.parametrize("name", ["ch1-s001", "ch1-s002"])  # a movie scene and an in-engine one
def test_the_export_names_a_scene_changed_since_its_review(data, store, capsys, name):
    from fleet_review import pass2review as pr

    (data / name).mkdir(exist_ok=True)
    (data / name / "pass2.json").write_text(json.dumps(DOC), encoding="utf-8")

    def said() -> list[str]:
        capsys.readouterr()
        assert cli.main(["export", "--data", str(data)]) == 0
        return capsys.readouterr().out.splitlines()

    def waiting(lines) -> list[str]:
        return [x for x in lines if "not reviewed yet" in x]

    line = f"{name}: changed since its review: save it on its Pass 2 page"
    before = said()
    assert line not in before and waiting(before)
    store.add(name, pr.TEXTS, "confirm", {"entries": []}, based_on="0" * 64)
    after = said()
    assert line in after
    assert waiting(after) != waiting(before)  # no longer counted as never reviewed
    assert not any("scene card refused" in x for x in after)
    assert not (data / name / "scene-card.json").exists()


def test_a_card_is_removed_from_the_mod_s_folder_once_its_scene_changed(data, store, capsys):
    reviewed(data, store)
    assert cli.main(["export", "--data", str(data)]) == 0
    assert list(data.glob("ch1/scene-cards/*/scene-card.json"))
    (data / "ch1-s002" / "pass2.json").write_text(json.dumps({**DOC, "key": "k2"}), "utf-8")
    capsys.readouterr()
    assert cli.main(["export", "--data", str(data)]) == 0
    assert "ch1-s002: changed since its review" in capsys.readouterr().out
    assert not list(data.glob("ch1/scene-cards/*/scene-card.json"))


def test_a_null_event_is_a_reason_not_a_crash(data, store, capsys):
    reviewed(data, store)
    change_scene(data, event=None)
    assert cli.main(["export", "--data", str(data)]) == 0
    assert "ch1-s002: no card for the mod: no game event name" in capsys.readouterr().out
    assert step(data, store).note == "No card for the mod: ch1-s002: no game event name."


def test_a_card_of_another_kind_than_the_scene_is_refused(tmp_path):
    good, bad = export.mod_cards(tmp_path, {"a": MOVIE}, {"a": ("ch1", "demo_001", "evt")})
    assert good == {} and bad == {"a": "its texts are for a movie scene, the scene is evt"}


def test_the_counts_hold_in_a_folder_named_like_the_mod_s(data, store, capsys, tmp_path_factory):
    reviewed(data, store)
    there = tmp_path_factory.mktemp("other") / "scene-cards"
    shutil.copytree(data, there)
    assert cli.main(["export", "--data", str(there)]) == 0
    said = capsys.readouterr().out
    assert "1 scene card(s)" in said and "0 card file(s)" in said
    assert said.count("copy") == 1
    assert "not reviewed yet, so no card for the mod" in said


def test_a_leftover_is_not_counted_as_a_scene_to_review(data, store, capsys):
    def waiting():
        capsys.readouterr()
        assert cli.main(["export", "--data", str(data)]) == 0
        return [x for x in capsys.readouterr().out.splitlines() if "not reviewed yet" in x]

    before = waiting()
    sha = json.loads((data / "ch1" / "borders.json").read_text(encoding="utf-8"))["source_sha256"]
    value = {"chapter": "ch1", "as": "scene", "start": 1.0, "end": 4.0, "source_sha256": sha}
    store.add("ch1-x001", "leftover", "set", value, based_on=sha)
    assert "ch1-x001" in export.scene_views(export.load_scenes(data, store), store)
    assert before and waiting() == before


def _movie_doc() -> dict:
    """The movie validate golden as a pass2.json, its one cue holding a folded-in neighbour (ADR 0114)."""
    case = json.loads((GOLDEN / "validate-v2-movie-valid.json").read_text(encoding="utf-8"))
    by = {a["id"]: a for a in case["answer"]["entries"]}
    entries = [
        {**e, **{k: v for k, v in by[e["id"]].items() if k != "id"}} for e in case["skeleton"]
    ]
    entries[1] |= {"at": 6.2, "shot_at": 4.0, "silence_after": 1.3, "gap": 4.3, "room": 4.3, "fits_chars": 52,
                   "merged_from": [2.0]}  # fmt: skip
    return {"scene": "ch1-s001", "kind": "movie", "checks": case["checks"], "entries": entries}


def _card(doc: dict) -> dict:
    texts = {
        "entries": [
            {k: e[k] for k in ("id", "brief", "full", "importance") if k in e}
            for e in doc["entries"]
        ]
    }
    return export.scene_card(doc, texts, None, None)


def test_a_movie_cue_carries_when_it_sits_its_shot_and_the_silence_after_it():
    # ADR 0115: the mod's narration times itself by at and may use shot_at and silence_after
    cue = export.mod_card(_card(_movie_doc()), "demo_001")["entries"][1]
    assert cue["type"] == "cue" and (cue["at"], cue["shot_at"], cue["silence_after"]) == (
        6.2,
        4.0,
        1.3,
    )


def test_a_movie_cue_no_longer_carries_the_gap_the_room_or_the_characters_that_fit():
    cue = export.mod_card(_card(_movie_doc()), "demo_001")["entries"][1]
    assert not {"gap", "room", "fits_chars", "merged_from"} & set(cue)


def test_an_in_engine_entry_keeps_its_room():
    case = json.loads((GOLDEN / "validate-v2-valid.json").read_text(encoding="utf-8"))
    by = {a["id"]: a for a in case["answer"]["entries"]}
    entries = [
        {**e, **{k: v for k, v in by[e["id"]].items() if k != "id"}} for e in case["skeleton"]
    ]
    entries[2] |= {"fits_chars": 105}
    doc = {"scene": "ch1-s002", "kind": "evt", "checks": case["checks"], "entries": entries}
    cue = _card(doc)["entries"][2]
    assert cue["room"] == 7.0 and cue["fits_chars"] == 105


def test_the_exported_card_does_not_carry_what_was_folded_into_a_cue():
    card = _card(_movie_doc())
    assert isinstance(card, dict) and not any("merged_from" in e for e in card["entries"])
