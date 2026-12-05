"""ADR 0080: the reviewer places a speaker code cannot locate; `describe_placed` and `fleet-pass2 bible --placed`
describe only that speaker, from a crop around the click, through the bible-sf6 path. Fakes only: no model, no ffmpeg."""

import hashlib
import json

import pytest
from fleet_worker.pass2 import cli, config, frames, llm, speaker_bible
from fleet_worker.pass2.frames import crop_rect
from test_pass2_geometry import Grabber, _ch, _describe, _ilse_only_event

# ch1-s002: Ilse (spk-01, char-01) is located by the event; Bram (spk-02, char-02) has no box, so he needs placing.
# His line is heard 111-113 in shot 5 (109-115): the frame is grabbed at 112.0 s.


def _draft(tmp_path, evts=None):
    g = Grabber()
    fr = frames.Frames(tmp_path / "source.mp4", grab=g.grab, crop=g.crop)
    return speaker_bible.run(
        _ch(tmp_path), tmp_path / "data", _describe, "m:1", "d" * 64, config.defaults(),
        evts=evts or {"ch1-s002": _ilse_only_event()}, frames=fr,
    )  # fmt: skip


def _place(x=0.8, y=0.5, eid="char-02", shot=5):
    return {eid: {"scene": "ch1-s002", "shot": shot, "x": x, "y": y}}


def _describe_placed(tmp_path, draft, places, ask=_describe, **kw):
    g = Grabber()
    fr = frames.Frames(tmp_path / "source.mp4", grab=g.grab, crop=g.crop)
    out = speaker_bible.describe_placed(
        _ch(tmp_path), tmp_path / "data", draft, places, ask, config.defaults(), fr, **kw
    )
    return out, g


def test_the_box_is_a_constant_share_of_the_frame_centred_on_the_click_and_kept_inside():
    assert (speaker_bible.PLACE_BOX_W, speaker_bible.PLACE_BOX_H) == (0.30, 0.70)
    x0, y0, x1, y1 = speaker_bible.place_box(0.5, 0.5)
    assert (x0, y0, x1, y1) == pytest.approx((0.35, 0.15, 0.65, 0.85))
    assert speaker_bible.place_box(0.0, 0.0) == pytest.approx(
        (0.0, 0.0, 0.30, 0.70)
    )  # shifted, not shrunk
    assert speaker_bible.place_box(1.0, 1.0) == pytest.approx((0.70, 0.30, 1.0, 1.0))


def test_a_placed_speaker_is_described_from_a_crop_around_the_click_with_the_sf6_call(tmp_path):
    draft = _draft(tmp_path)
    seen = []

    def ask(payload, note, images=None, version=None):
        seen.append((payload, note, images, version))
        return _describe(payload, note, images, version)

    (out, skipped), g = _describe_placed(tmp_path, draft, _place(), ask)
    assert skipped == []
    ((payload, _, images, version),) = seen
    assert version == "bible-sf6" and images == [b"\xff\xd8crop"]
    assert payload["speaker"] == "spk-02" and payload["crops"] == 1 and "candidates" not in payload
    ilse = draft["entities"][0]
    assert payload["others"] == [
        {"label": ilse["label"], "full": ilse["full"]}
    ]  # not the blank card
    assert g.crops == [(112.0, crop_rect(speaker_bible.place_box(0.8, 0.5)))] and g.full == []
    got = out["char-02"]
    assert (got["scene"], got["shot"], got["x"], got["y"]) == ("ch1-s002", 5, 0.8, 0.5)
    assert got["box"] == pytest.approx(list(speaker_bible.place_box(0.8, 0.5)))
    assert got["label"] == "the courier 02" and got["full"].startswith("A tall guard")


def test_the_glossary_reaches_the_placed_call(tmp_path):
    draft, seen = _draft(tmp_path), []
    lore = [{"id": "g1", "looks": "small", "misread": ["ears are ears"], "lookalike": True}]

    def ask(payload, note, images=None, version=None):
        seen.append(payload)
        return _describe(payload, note, images, version)

    _describe_placed(tmp_path, draft, _place(), ask, lore=lore)
    assert seen[0]["glossary"] == lore


def test_the_answers_file_records_via_placed_and_the_draft_is_not_touched(tmp_path):
    draft = _draft(tmp_path)
    before = json.dumps(draft, sort_keys=True)
    answers: dict = {}
    _describe_placed(tmp_path, draft, _place(), answers=answers)
    assert answers["char-02"]["via"] == "placed" and answers["char-02"]["outcome"] == "accepted"
    assert json.dumps(draft, sort_keys=True) == before


def test_a_placed_answer_is_repaired_like_an_sf6_answer(tmp_path):
    draft, notes = _draft(tmp_path), []

    def ask(payload, note, images=None, version=None):
        notes.append(note)
        return (
            {"label": "the courier"}
            if len(notes) == 1
            else _describe(payload, note, images, version)
        )

    (out, skipped), _ = _describe_placed(tmp_path, draft, _place(), ask)
    assert len(notes) == 2 and notes[0] == "" and "invalid" in notes[1]
    assert skipped == [] and "char-02" in out


def test_ids_that_cannot_be_placed_are_skipped_without_a_call(tmp_path):
    draft, calls = _draft(tmp_path), []

    def ask(*a, **k):
        calls.append(1)
        return {}

    bad = {
        **_place(eid="char-01"),
        **_place(eid="char-09"),
        **_place(shot=3),
    }  # located; unknown; wrong shot
    bad["char-02"] = bad.pop("char-02")
    (out, skipped), _ = _describe_placed(tmp_path, draft, bad, ask)
    assert calls == [] and out == {}
    assert sorted(s["entity"] for s in skipped) == ["char-01", "char-02", "char-09"]
    assert {s["reason"] for s in skipped} == {"not-placeable"}


# --- the CLI ---


def _cli_setup(tmp_path, monkeypatch):
    draft = _draft(tmp_path)
    folder = tmp_path / "data" / "ch1"
    cli._write(folder / "bible.draft.json", draft)
    raw = (folder / "bible.draft.json").read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    cli._write(folder / "bible.places.json", {"schema": "bible-places-v1", "chapter": "ch1", "draft_sha256": sha,
                                              "places": _place()})  # fmt: skip
    cli._write(folder / "bible.answers.json", {"schema": "bible-answers-v1", "chapter": "ch1", "model": "m:1",
                                               "prompt_version": "bible-sf5", "answers": {"char-01": {"via": "geometry"}}})  # fmt: skip
    g, asked = Grabber(), []

    def ask(_client, _model, version, payload, *, note="", images=None, **_k):
        asked.append((version, payload["speaker"]))
        return llm.Reply(json.dumps(_describe(payload, note, images, version)), 0.0, 1, "stop")

    monkeypatch.setattr(cli.frames_mod, "source_video", lambda d, c: tmp_path / "source.mp4")
    monkeypatch.setattr(cli.frames_mod, "ffmpeg", lambda: "ffmpeg")
    real = frames.Frames
    monkeypatch.setattr(
        cli.frames_mod, "Frames", lambda v, exe=None: real(v, grab=g.grab, crop=g.crop)
    )
    monkeypatch.setattr(cli.llm, "served_digest", lambda *_: "d" * 64)
    monkeypatch.setattr(cli.llm, "ask", ask)
    return folder, raw, sha, asked


def _args(tmp_path, *more):
    return ["bible", "--data", str(tmp_path / "data"), "--chapter", "ch1", "--table", str(tmp_path / "table"),
            "--model", "m:1", "--placed", *more]  # fmt: skip


def test_the_cli_placed_writes_bible_placed_json_and_leaves_the_draft_and_other_answers(
    tmp_path, monkeypatch
):
    folder, raw, sha, asked = _cli_setup(tmp_path, monkeypatch)
    assert cli.main(_args(tmp_path)) == 0
    assert asked == [("bible-sf6", "spk-02")]  # only the placed speaker
    placed = json.loads((folder / "bible.placed.json").read_text(encoding="utf-8"))
    assert set(placed) == {
        "schema",
        "chapter",
        "draft_sha256",
        "model",
        "model_digest",
        "prompt_version",
        "entities",
    }
    assert (placed["draft_sha256"], placed["chapter"], placed["model"], placed["prompt_version"]) == (
        sha, "ch1", "m:1", "bible-sf6")  # fmt: skip
    assert set(placed["entities"]) == {"char-02"}
    assert set(placed["entities"]["char-02"]) == {"scene", "shot", "x", "y", "box", "label", "full"}
    assert (folder / "bible.draft.json").read_bytes() == raw  # never rewritten
    answers = json.loads((folder / "bible.answers.json").read_text(encoding="utf-8"))["answers"]
    assert answers["char-02"]["via"] == "placed" and answers["char-01"] == {"via": "geometry"}


def test_the_cli_placed_refuses_a_places_file_for_another_draft(tmp_path, monkeypatch, capsys):
    folder, _, _, asked = _cli_setup(tmp_path, monkeypatch)
    cli._write(folder / "bible.places.json", {"schema": "bible-places-v1", "chapter": "ch1",
                                              "draft_sha256": "0" * 64, "places": _place()})  # fmt: skip
    assert cli.main(_args(tmp_path)) == 1
    assert asked == [] and not (folder / "bible.placed.json").exists()
    assert "another draft" in capsys.readouterr().err
