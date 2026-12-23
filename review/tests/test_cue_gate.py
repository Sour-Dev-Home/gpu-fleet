"""A movie's card goes to the mod only when fleet-pass2 check passed for exactly its cues (ADR 0146). Invented data."""

import hashlib
import json

import pytest
from fleet_review import cli, export, pipeline_state
from fleet_review.runner import Runner
from fleet_review.sources import load_scenes

START = 0.0
CUE = {"id": "silent:1", "type": "silent", "seq": 2, "at": 4.5, "brief": "A gate opens.", "full": "A gate opens."}  # fmt: skip
MANIFEST = "shot\tpiece\tstart\tlength\tfile\tsha256\n001\t1\t0.000\t10.000\tshots/1.mp4\taa\n"
EVENT = "e01_006_001"


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def card(**cue):
    return {"schema": "scene-card-v2", "scene": "ch1-s001", "kind": "movie", "entries": [
        {"id": "card", "type": "card", "seq": 1, "brief": "A yard."}, {**CUE, **cue},
        {"id": "recap", "type": "recap", "seq": 3, "brief": "They left."}]}  # fmt: skip


def checked(data, verdict="pass", accepted=False, scene="ch1-s001", start=START, manifest=MANIFEST):
    """What fleet-pass2 check writes for CUE (the worker's test pins the same hashes)."""
    folder = data / scene
    folder.mkdir(exist_ok=True)
    (folder / "manifest.tsv").write_text(manifest, encoding="utf-8")
    rows = sorted(line.split("\t") for line in manifest.splitlines()[1:])
    footage = [f"{start:.3f}", [[int(r[0]), int(r[1]), r[2], r[3], r[5]] for r in rows]]
    one = sha('["silent:1", 4.5, "A gate opens."]')
    (folder / "cue-check.json").write_text(json.dumps({
        "version": "cue-check-v1", "cues_sha256": sha(json.dumps([one])), "footage_sha256": sha(json.dumps(footage)),
        "cues": [{"id": "silent:1", "sha256": one, "verdict": verdict}],
        "accepted": [one] if accepted else []}), encoding="utf-8")  # fmt: skip


def borders(data, start=START):
    (data / "ch1").mkdir(exist_ok=True)
    (data / "ch1" / "borders.confirmed.json").write_text(json.dumps(
        {"chapter": "ch1", "scenes": [{"scene": "ch1-s001", "start": start}]}), encoding="utf-8")  # fmt: skip


def gate(data, the_card=None):
    where = {"ch1-s001": ("ch1", EVENT, "movie")}
    good, bad = export.mod_cards(data, {"ch1-s001": the_card or card()}, where)
    return bad.get("ch1-s001") if not good else None


def test_a_movie_card_with_no_check_is_held(tmp_path):
    borders(tmp_path)
    assert gate(tmp_path) == "cues not checked"


@pytest.mark.parametrize(
    ("verdict", "accepted", "why"),
    [
        ("pass", False, None),
        ("fail", False, "cue check failed: silent:1"),
        ("fail", True, None),
        ("unchecked", False, "cues not checked: silent:1"),
    ],
    ids=["passed", "failed", "accepted", "unchecked"],
)
def test_the_checks_verdict_decides(tmp_path, verdict, accepted, why):
    borders(tmp_path)
    checked(tmp_path, verdict, accepted)
    assert gate(tmp_path) == why


@pytest.mark.parametrize("changed", [{"brief": "A door opens."}, {"at": 4.7}, {"id": "silent:2"}])
def test_a_check_holds_only_for_the_cues_it_saw(tmp_path, changed):
    borders(tmp_path)
    checked(tmp_path, "fail", accepted=True)
    assert gate(tmp_path, card(**changed)) == "cues not checked"


def test_a_check_holds_only_for_the_footage_it_saw(tmp_path):
    borders(tmp_path)
    checked(tmp_path)
    (tmp_path / "ch1-s001" / "manifest.tsv").write_text(MANIFEST.replace("aa", "bb"), "utf-8")
    assert gate(tmp_path) == "cues not checked"
    checked(tmp_path)
    borders(tmp_path, start=1.0)  # the scene's start moved: every cue now sits on other frames
    assert gate(tmp_path) == "cues not checked"


def test_a_movie_card_with_no_cue_needs_no_check(tmp_path):
    bare = card()
    del bare["entries"][1]
    assert gate(tmp_path, bare) is None


# ---- through the export ----
@pytest.fixture
def movie(data, store, monkeypatch):
    """ch1-s001, its border confirmed, with the card `movie[0]` as the reviewed one."""
    s = next(x for x in load_scenes(data) if x.scene == "ch1-s001")
    for k, value in (("start", s.start), ("end", s.end)):
        store.add("ch1-s001", f"border.{k}", "confirm", value, based_on=s.sha256)
    (data / "ch1-s001").mkdir()
    now = [card()]

    def the_card(data, name, store, blocked=None):
        return now[0] if name == "ch1-s001" else export.NOT_REVIEWED

    monkeypatch.setattr(export, "_scene_card_for", the_card)
    monkeypatch.setattr(pipeline_state, "_scene_card_for", the_card)
    return now


def mod_file(data):
    return data / "ch1" / "scene-cards" / EVENT / "scene-card.json"


def kept(data):
    return json.loads((data / "ch1-s001" / "cue-exported.json").read_text(encoding="utf-8"))["cues"]


def run_export(data):
    assert cli.main(["export", "--data", str(data)]) == 0


def test_the_export_says_why_then_writes_the_card_once_checked(data, movie, capsys):
    run_export(data)
    assert not mod_file(data).exists()
    assert "ch1-s001: no card for the mod: cues not checked" in capsys.readouterr().out
    own = json.loads((data / "ch1-s001" / "scene-card.json").read_text(encoding="utf-8"))
    assert own == card()  # what the check reads
    checked(data)
    run_export(data)
    assert json.loads(mod_file(data).read_text(encoding="utf-8"))["entries"][1]["type"] == "cue"
    assert kept(data) == [{"id": "silent:1", "at": 4.5, "brief": "A gate opens.", "full": "A gate opens."}]  # fmt: skip


def test_the_texts_of_the_last_exported_card_outlast_the_card(data, movie):
    checked(data)
    run_export(data)
    movie[0] = card(brief="A door opens.")
    run_export(data)
    assert not mod_file(data).exists()
    assert [e["brief"] for e in kept(data)] == ["A gate opens."]


def test_a_card_exported_before_the_check_existed_keeps_its_texts(data, movie):
    mod_file(data).parent.mkdir(parents=True)
    mod_file(data).write_text(json.dumps(export.mod_card(card(brief="An old gate."), EVENT)), "utf-8")  # fmt: skip
    run_export(data)
    assert not mod_file(data).exists()
    assert [e["brief"] for e in kept(data)] == ["An old gate."]


def test_its_texts_are_kept_too_when_the_scene_has_no_card_at_all(data, movie):
    mod_file(data).parent.mkdir(parents=True)
    mod_file(data).write_text(json.dumps(export.mod_card(card(), EVENT)), "utf-8")
    movie[0] = "an entry is marked wrong"
    run_export(data)
    assert not mod_file(data).exists()
    assert [e["brief"] for e in kept(data)] == ["A gate opens."]


def test_the_export_row_says_which_movies_need_the_check_and_how(data, store, movie):
    def note():
        got = pipeline_state.facts(data, "ch1", store, Runner(data, env={}), lambda s: False)
        return got["export"].note

    command = "fleet-pass2 check --data <data> --chapter ch1 --table <table> --scene ch1-s001"
    assert note().startswith("No card for the mod: ch1-s001: cues not checked.")
    assert note().endswith(command)
    run_export(data)
    checked(data, "fail")
    assert note() == "No card for the mod: ch1-s001: cue check failed: silent:1."
    checked(data)
    assert note() is None
