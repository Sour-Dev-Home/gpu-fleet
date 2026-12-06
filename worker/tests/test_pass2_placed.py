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


@pytest.mark.parametrize("old", [[1, 2], "text", {"answers": [1]}])
def test_a_damaged_answers_file_starts_a_fresh_one(tmp_path, monkeypatch, capsys, old):
    # final review M11: the placed file is already written; a bad answers file must not end in a traceback
    folder, _, _, _ = _cli_setup(tmp_path, monkeypatch)
    cli._write(folder / "bible.answers.json", old)
    assert cli.main(_args(tmp_path)) == 0
    assert "Traceback" not in capsys.readouterr().err
    doc = json.loads((folder / "bible.answers.json").read_text(encoding="utf-8"))
    assert doc["schema"] == "bible-answers-v1" and set(doc["answers"]) == {"char-02"}


def test_placed_reads_the_existing_draft_with_no_replace_and_moves_nothing(tmp_path, monkeypatch):
    # final review I3: only a new draft needs --replace; --placed never rewrites or moves the draft
    folder, raw, _, _ = _cli_setup(tmp_path, monkeypatch)
    assert cli.main(_args(tmp_path)) == 0
    assert (folder / "bible.draft.json").read_bytes() == raw
    assert sorted(p.name for p in folder.glob("bible.draft*.json")) == ["bible.draft.json"]


def test_the_cli_placed_refuses_a_places_file_for_another_draft(tmp_path, monkeypatch, capsys):
    folder, _, _, asked = _cli_setup(tmp_path, monkeypatch)
    cli._write(folder / "bible.places.json", {"schema": "bible-places-v1", "chapter": "ch1",
                                              "draft_sha256": "0" * 64, "places": _place()})  # fmt: skip
    assert cli.main(_args(tmp_path)) == 1
    assert asked == [] and not (folder / "bible.placed.json").exists()
    assert "another draft" in capsys.readouterr().err


def test_the_cli_placed_refuses_a_places_file_with_no_draft_sha(tmp_path, monkeypatch, capsys):
    folder, _, _, asked = _cli_setup(tmp_path, monkeypatch)
    cli._write(folder / "bible.places.json", {"schema": "bible-places-v1", "chapter": "ch1",
                                              "places": _place()})  # fmt: skip
    assert cli.main(_args(tmp_path)) == 1
    assert asked == [] and not (folder / "bible.placed.json").exists()
    assert "another draft" in capsys.readouterr().err


@pytest.mark.parametrize("doc", [[1, 2], "text", {"draft_sha256": "SHA", "places": [1]}])
def test_the_cli_placed_refuses_a_places_file_that_is_not_the_shape_it_expects(
    tmp_path, monkeypatch, capsys, doc
):
    folder, _, sha, asked = _cli_setup(tmp_path, monkeypatch)
    if isinstance(doc, dict):
        doc = {**doc, "draft_sha256": sha}
    cli._write(folder / "bible.places.json", doc)
    assert cli.main(_args(tmp_path)) == 1
    assert asked == [] and "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize(
    "bad",
    [
        {"scene": "ch1-s002", "shot": 5, "y": 0.5},  # no x
        {"scene": "ch1-s002", "shot": 5, "x": 1.5, "y": 0.5},  # out of range
        {"scene": "ch1-s002", "shot": 5, "x": True, "y": 0.5},  # a bool is not a number here
        {"scene": "ch1-s002", "x": 0.5, "y": 0.5},  # no shot
        {"shot": 5, "x": 0.5, "y": 0.5},  # no scene
        "nope",
    ],
)
def test_a_bad_place_is_skipped_for_that_entity_with_exit_code_3(
    tmp_path, monkeypatch, capsys, bad
):
    folder, _, sha, asked = _cli_setup(tmp_path, monkeypatch)
    cli._write(folder / "bible.places.json", {"schema": "bible-places-v1", "chapter": "ch1",
                                              "draft_sha256": sha, "places": {"char-02": bad}})  # fmt: skip
    assert cli.main(_args(tmp_path)) == 3
    assert asked == []
    err = capsys.readouterr().err
    assert "char-02: skipped, bad-place" in err and "Traceback" not in err


def test_a_speaker_missing_from_the_names_is_skipped_not_a_traceback(tmp_path):
    draft = _draft(tmp_path)
    for e in draft["entities"]:
        if e["id"] == "char-02":
            e["speaker"] = "spk-99"
    (out, skipped), _ = _describe_placed(tmp_path, draft, _place())
    assert out == {} and [(s["entity"], s["reason"]) for s in skipped] == [
        ("char-02", "not-placeable")
    ]


def test_describe_placed_skips_a_bad_place_without_a_call(tmp_path):
    draft, calls = _draft(tmp_path), []

    def ask(*a, **k):
        calls.append(1)
        return {}

    (out, skipped), _ = _describe_placed(tmp_path, draft, _place(x=-0.1), ask)
    assert calls == [] and out == {} and [s["reason"] for s in skipped] == ["bad-place"]


def test_placed_with_no_frames_or_pick_is_an_argument_error(tmp_path, capsys):
    for flag in ("--no-frames", "--pick"):
        with pytest.raises(SystemExit) as e:
            cli.main(_args(tmp_path, flag))
        assert e.value.code == 2
    assert "--placed" in capsys.readouterr().err


def test_the_frames_help_does_not_promise_the_sf5_default():
    h = next(a.help for a in cli._parser()._subparsers._group_actions[0].choices["bible"]._actions
             if "--frames" in a.option_strings)  # fmt: skip
    assert "bible-sf5 (default)" not in h and "--evt-dir" in h


def test_the_cli_placed_refuses_a_model_with_no_vision_capability(tmp_path, monkeypatch, capsys):
    _, _, _, asked = _cli_setup(tmp_path, monkeypatch)
    monkeypatch.setattr(cli.llm, "capabilities", lambda *_: ["completion"])
    assert cli.main(_args(tmp_path)) == 1
    assert asked == [] and "no vision capability" in capsys.readouterr().err


# --- findings 1 and 2c-e: the bible run's note and summary; describe_placed's own guards ---


def _bible_args(tmp_path, *more):
    return ["bible", "--data", str(tmp_path / "data"), "--chapter", "ch1", "--table", str(tmp_path / "table"),
            "--model", "m:1", *more]  # fmt: skip


def test_a_frames_run_with_no_event_data_says_so_before_the_run_and_counts_the_cards(
    tmp_path, monkeypatch, capsys
):
    _cli_setup(tmp_path, monkeypatch)
    monkeypatch.setattr(cli.llm, "capabilities", lambda *_: ["vision"])
    assert cli.main(_bible_args(tmp_path, "--replace")) == 0
    cap = capsys.readouterr()
    assert "no --evt-dir: code cannot locate any speaker" in cap.err and "--pick" in cap.err
    assert "2 entities in bible.draft.json (2 need placing)" in cap.out


def test_no_note_with_event_data_or_pick_or_no_frames(tmp_path, monkeypatch, capsys):
    _cli_setup(tmp_path, monkeypatch)
    monkeypatch.setattr(cli.llm, "capabilities", lambda *_: ["vision"])
    for more in (["--pick"], ["--no-frames"]):
        assert cli.main(_bible_args(tmp_path, "--replace", *more)) == 0
        assert "no --evt-dir" not in capsys.readouterr().err


def _two_candidate_draft(tmp_path):
    draft = _draft(tmp_path)
    bram = next(e for e in draft["entities"] if e["id"] == "char-02")
    first = bram["candidates"][0]
    other = {**first, "shot": 3, "line": first["line"].replace("4", "3")}
    other.pop("t")  # no stored time (a draft from before I1): computed from its own line
    bram["candidates"] = [first, other]  # the click is on the second
    return draft, first, other


def test_the_crop_is_taken_at_the_clicked_candidates_time_not_the_first(tmp_path):
    draft, first, other = _two_candidate_draft(tmp_path)
    assert first["line"] != other["line"]
    _, g = _describe_placed(tmp_path, draft, _place(shot=3))
    assert len(g.crops) == 1 and g.crops[0][0] != 112.0  # 112.0 is the first candidate's time
    assert g.crops[0][0] == pytest.approx(
        104.1
    )  # line 3 (102-104) clamped into shot 3 (starts at 104)


def test_a_place_me_cards_candidates_carry_the_frame_time_code_crops_at(tmp_path):
    # final review I1: the page shows the frame the worker crops, so the click is on the same picture
    draft = _draft(tmp_path)
    bram = next(e for e in draft["entities"] if e["id"] == "char-02")
    ch = _ch(tmp_path)
    shots = {
        s["scene"]: speaker_bible.scene_shots(tmp_path / "data", s["scene"], s["start"])
        for s in ch.scenes
    }
    entry = {"candidates": bram["candidates"]}
    assert [c["t"] for c in bram["candidates"]] == speaker_bible.frame_times(ch, entry, shots)
    assert bram["candidates"][0]["t"] == 112.0
    ilse = next(e for e in draft["entities"] if e["id"] == "char-01")
    assert all("t" not in c for c in ilse["candidates"])  # only place-me cards need a click frame


def test_describe_placed_crops_at_the_candidates_stored_time(tmp_path):
    draft = _draft(tmp_path)
    bram = next(e for e in draft["entities"] if e["id"] == "char-02")
    bram["candidates"][0]["t"] = 113.25  # the frame the page showed for the click
    _, g = _describe_placed(tmp_path, draft, _place())
    assert [c[0] for c in g.crops] == [113.25]


def test_a_placed_answer_that_copies_a_located_speakers_text_is_repaired_then_skipped(tmp_path):
    draft, notes = _draft(tmp_path), []

    def ask(payload, note, images=None, version=None):
        notes.append(note)
        return {"label": "the courier 02", "full": speaker_bible_full(draft)}

    (out, skipped), _ = _describe_placed(tmp_path, draft, _place(), ask)
    assert len(notes) == speaker_bible.BIBLE_ATTEMPTS and "copied" in notes[1]
    assert out == {} and skipped[0]["reason"] == "invalid" and skipped[0]["codes"] == ["copied"]


def speaker_bible_full(draft):
    return draft["entities"][0]["full"]


def test_a_role_speakers_placed_label_is_the_code_fixed_one(tmp_path):
    draft = _draft(tmp_path)
    ch = _ch(tmp_path)
    for sp in ch.names:
        if sp["speaker"] == "Bram":
            sp["box"] = "Guard"
    g = Grabber()
    fr = frames.Frames(tmp_path / "source.mp4", grab=g.grab, crop=g.crop)
    out, skipped = speaker_bible.describe_placed(
        ch, tmp_path / "data", draft, _place(), _describe, config.defaults(), fr
    )
    assert (
        skipped == [] and out["char-02"]["label"] == "the guard"
    )  # not the model's "the courier 02"


# --- finding 8: a located speaker is described from a crop of one person, so the loose copy flag is noise ---

_C6 = {
    "id": "char-06",
    "full": "A man wearing a dark pinstripe shirt and dark trousers, sitting on a stone ledge.",
}
_C7 = {
    "id": "char-07",
    "full": "A man with dark hair, wearing a red tunic and dark trousers, holding a blue object.",
}


def test_a_located_speakers_middling_similarity_is_not_a_copy_but_a_picked_ones_still_is():
    assert [p["code"] for p in speaker_bible.copied(_C6, [_C7], ["a person"])] == ["copied"]
    assert speaker_bible.copied(_C6, [_C7], ["a person"], located=True) == []


def test_a_located_speakers_real_copy_is_still_flagged():
    twin = {"id": "char-08", "full": _C7["full"].replace("blue", "green")}  # one word apart
    assert [p["code"] for p in speaker_bible.copied(twin, [_C7], ["a person"], located=True)] == [
        "copied"
    ]
    assert [p["code"] for p in speaker_bible.copied(twin, [_C7], [], located=True)] == ["copied"]
