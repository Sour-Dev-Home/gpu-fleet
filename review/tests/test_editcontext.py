"""What the scene editor shows beside each entry (ADR 0100): shots with pass 1's notes, lines with who the box
shows, stand-ins from the bible. Invented data only."""

import json

from fleet_review import editcontext
from test_listen import make_client, room  # noqa: F401  (fixtures)

URL = "/api/scene/ch1-s001/edit"
OBS = {"setting": "a grey pier", "people": [{"appearance": "a boatman in oilskins", "position": "left",
       "doing": "rowing"}], "actions": ["oars dip"], "on_screen_text": [], "camera": "wide",
       "confidence": "high"}  # fmt: skip
BIBLE = {"entities": [{"id": "char-01", "kind": "character", "label": "the lamplighter", "full": "A tall lamplighter.",
                       "speaker": "Tam", "also_speakers": [], "appearances": []},
                      {"id": "char-02", "kind": "character", "label": "", "full": "", "speaker": "Wren",
                       "also_speakers": [], "appearances": []}]}  # fmt: skip


def _piece(scene_dir, name, observation=True, text=None, version="describe-v1", sha="0" * 64):
    """A pass 1 piece, and/or its shot description under describe/ (ADR 0104). The manifest row's sha256 is
    always 64 zeros; `sha` is what the description says it was made from."""
    shot, piece = name.removesuffix(".json").split("-")
    manifest = scene_dir / "manifest.tsv"
    if not manifest.exists():
        manifest.write_text("shot\tpiece\tstart\tlength\tfile\tsha256\n", encoding="utf-8")
    with manifest.open("a", encoding="utf-8") as fh:
        fh.write(f"{shot}\t{piece}\t0\t1\tx.mp4\t{'0' * 64}\n")
    if observation:
        (scene_dir / "pass1").mkdir(exist_ok=True)
        (scene_dir / "pass1" / name).write_text(json.dumps({"observation": OBS}), encoding="utf-8")
    if text is not None:
        (scene_dir / "describe").mkdir(exist_ok=True)
        (scene_dir / "describe" / name).write_text(
            json.dumps({"version": version, "input_sha256": sha, "text": text}), encoding="utf-8"
        )


def test_notes_include_the_shots_description_in_piece_order(tmp_path):
    _piece(tmp_path, "001-2.json", text="He runs.")
    _piece(tmp_path, "001-1.json", text="A man stands.")
    _piece(tmp_path, "002-1.json", text="Another shot.")
    assert editcontext._notes(tmp_path, 1)["description"] == "A man stands.\nHe runs."


def test_notes_show_each_repeated_person_and_action_once(tmp_path):
    _piece(tmp_path, "001-1.json", text="x")
    p = {"appearance": "A courier", "position": "left", "doing": "waits"}
    obs = {**editcontext_obs(), "people": [p, {**p, "appearance": "a COURIER"}, p],
           "actions": ["Waits.", "waits. ", "Leaves.", "WAITS."]}  # fmt: skip
    (tmp_path / "pass1" / "001-1.json").write_text(
        json.dumps({"observation": obs}), encoding="utf-8"
    )
    notes = editcontext._notes(tmp_path, 1)
    assert notes["people"] == ["A courier (waits)"]
    assert notes["actions"] == ["Waits.", "Leaves."]


def editcontext_obs():
    return {"setting": "a square", "camera": "wide", "confidence": "high", "on_screen_text": []}


def test_a_shot_without_descriptions_has_an_empty_one(tmp_path):
    _piece(tmp_path, "001-1.json")
    assert editcontext._notes(tmp_path, 1)["description"] == ""


def test_only_describe_v1_files_and_readable_ones_count(tmp_path):
    _piece(tmp_path, "001-1.json", text="Old.", version="describe-v0")
    _piece(tmp_path, "001-2.json", text="Kept.")
    _piece(tmp_path, "001-3.json")
    (tmp_path / "describe" / "001-3.json").write_text("{broken", encoding="utf-8")
    assert editcontext._notes(tmp_path, 1)["description"] == "Kept."


def test_a_description_of_an_earlier_cut_adds_nothing(tmp_path):
    _piece(tmp_path, "001-1.json", text="Stale.", sha="f" * 64)
    _piece(tmp_path, "001-2.json", text="Fresh.")
    assert editcontext._notes(tmp_path, 1)["description"] == "Fresh."


def test_without_a_manifest_no_description_counts(tmp_path):
    _piece(tmp_path, "001-1.json", text="Orphan.")
    (tmp_path / "manifest.tsv").unlink()
    assert editcontext._notes(tmp_path, 1)["description"] == ""


def test_shots_carry_their_times_and_pass_1_notes(make_client, room):  # noqa: F811
    (room / "ch1-s001" / "pass1").mkdir()
    (room / "ch1-s001" / "pass1" / "002-1.json").write_text(
        json.dumps({"prompt_version": "pass1-v2", "observation": OBS}), encoding="utf-8"
    )
    (room / "ch1-s001" / "pass1" / "003-1.json").write_text("{broken", encoding="utf-8")
    shots = make_client().get(URL).json()["context"]["shots"]
    assert [(s["shot"], s["t"], s["end"]) for s in shots] == [
        (1, 0.0, 3.0),
        (2, 3.0, 7.0),
        (3, 7.0, 10.0),
    ]
    assert shots[1] == {"shot": 2, "t": 3.0, "end": 7.0, "setting": "a grey pier",
                        "people": ["a boatman in oilskins (rowing)"], "actions": ["oars dip"],
                        "description": ""}  # fmt: skip
    assert (shots[0]["setting"], shots[2]["people"]) == ("", []), (
        "no notes, or unreadable ones: empty"
    )


def test_lines_say_who_the_box_shows_and_their_text(make_client):  # noqa: F811
    lines = make_client().get(URL).json()["context"]["lines"]
    assert lines[0] == {"key": "e01_006_001:1", "who": "Lamplighter", "text": "The tide is turning early.",
                        "t": 2.0, "end": 4.0}  # fmt: skip
    assert [x["key"] for x in lines] == ["e01_006_001:1", "e01_006_001:2"]


def test_without_the_table_a_line_has_no_text(make_client):  # noqa: F811
    lines = make_client(table=False).get(URL).json()["context"]["lines"]
    assert lines and all(x["text"] is None for x in lines)


def test_stand_ins_come_from_the_bible_by_speaker(make_client, room):  # noqa: F811
    c = make_client()
    assert c.get(URL).json()["context"]["stand_ins"] == {}, "no bible yet"
    (room / "ch1" / "bible.draft.json").write_text(json.dumps(BIBLE), encoding="utf-8")
    ctx = c.get(URL).json()["context"]
    assert ctx["stand_ins"]["tam"] == {"name": "Tam", "stand_in": "the lamplighter",
                                       "href": "/chapter/ch1/bible#c=char-01"}  # fmt: skip
    assert ctx["stand_ins"]["wren"]["stand_in"] is None and ctx["bible"] == "/chapter/ch1/bible"


def _context(make):
    r = make().get(URL)
    assert r.status_code == 200
    return r.json()["context"]


def test_an_unparseable_bible_leaves_no_stand_ins(make_client, room):  # noqa: F811
    (room / "ch1" / "bible.draft.json").write_text("{broken", encoding="utf-8")
    assert _context(make_client)["stand_ins"] == {}


def test_a_bible_card_without_an_id_leaves_no_stand_ins(make_client, room):  # noqa: F811
    bad = {"entities": [{"kind": "character", "label": "x", "speaker": "Tam"}]}
    (room / "ch1" / "bible.draft.json").write_text(json.dumps(bad), encoding="utf-8")
    assert _context(make_client)["stand_ins"] == {}


def test_a_missing_manifest_leaves_no_shots(make_client, room):  # noqa: F811
    (room / "ch1-s001" / "manifest.tsv").unlink()
    assert _context(make_client)["shots"] == []


def test_a_bad_manifest_leaves_no_shots(make_client, room):  # noqa: F811
    (room / "ch1-s001" / "manifest.tsv").write_text("nonsense\nrow\n", encoding="utf-8")
    assert _context(make_client)["shots"] == []


def test_a_scene_without_lines_has_none(make_client, room):  # noqa: F811
    (room / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": []}), encoding="utf-8"
    )
    assert _context(make_client)["lines"] == []
