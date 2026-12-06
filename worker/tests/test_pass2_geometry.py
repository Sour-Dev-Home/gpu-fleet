"""bible-sf6 (ADR 0074 amendment): in an event scene, code locates the speaker from the game's camera and actor data
and the model only describes a crop of them. Synthetic data only: invented EVT bytes, a faked grabber, a faked model."""

import json
import tempfile

import pytest
from evt_fixtures import PERSON, build_evt, camera, cmd, place
from fleet_worker.packaged import load_prompt, load_schema
from fleet_worker.pass2 import bundle, config, evt, frames, speaker_bible
from pass2_fixtures import make_chapter

# --- the version ---


def test_sf6_describes_a_crop_and_picks_nothing_with_its_own_prompt_schema_and_options():
    assert config.GEOMETRY_BIBLE_VERSION == "bible-sf6" and "bible-sf6" in config.FRAME_VERSIONS
    text = load_prompt("bible-sf6")
    for word in ("crop", "centred", "others", "glossary", "lookalike", "misread", "label", "full"):
        assert word in text
    for word in ("picks", "candidate", "staging", "described_as"):
        assert word not in text  # nothing to pick: code located the speaker
    assert text != load_prompt("bible-sf5")
    schema = load_schema("bible-sf6")
    assert schema["required"] == ["label", "full"] and set(schema["properties"]) == {
        "label",
        "full",
    }
    sf5 = load_schema("bible-sf5")["properties"]
    assert schema["properties"] == {k: sf5[k] for k in ("label", "full")}
    o = config.OPTIONS["bible-sf6"]
    assert o == {
        "temperature": 0,
        "seed": 0,
        "num_ctx": 24576,
        "num_predict": 1024,
        "use_mmap": False,
    }
    assert (
        o["num_ctx"] >= 12 * bundle.IMAGE_TOKENS + 2000 + o["num_predict"]
    )  # twelve crops, a short text, the answer


# --- the run ---

# ch1-s002 (starts 100.0 s): Ilse's line is heard 102-104 (shot 2: 102-104), Bram's 111-113 (shot 5: 109-115).
# The event: Ilse (resource 7) stands at the origin, Bram (8) at x = 1000; the first camera shows Ilse from 100 s,
# the second shows Bram from 109 s. Msg_ k is the k-th heard line: frame 60 is 2.0 s, frame 330 is 11.0 s.
CAM_ILSE, CAM_BRAM = camera((0, 100, 500)), camera((1000, 100, 500))


def _event(extra=()):
    return evt.parse(build_evt(
        [(1, PERSON, 7), (2, PERSON, 8)],
        [cmd("MSD_", 0, 1, place(0, 0, 0)), cmd("MSD_", 0, 2, place(1000, 0, 0)),
         cmd("Msg_", 60), cmd("Msg_", 330),
         cmd("CSD_", 0, data=CAM_ILSE), cmd("CSD_", 270, data=CAM_BRAM), *extra],
    ))  # fmt: skip


def _ch(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    return bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table", need_bible=False)


class Grabber:
    """Fake ffmpeg: records full-frame grabs and crops (time, rectangle); the bytes say which."""

    def __init__(self):
        self.full: list[float] = []
        self.crops: list[tuple[float, tuple]] = []
        self.paths: list = []

    def grab(self, video, t, out):
        self.full.append(t)
        self.paths.append(out)
        out.write_bytes(b"\xff\xd8full")
        return out.read_bytes()

    def crop(self, video, t, rect, out):
        self.crops.append((t, rect))
        self.paths.append(out)
        out.write_bytes(b"\xff\xd8crop")
        return out.read_bytes()


FULLS = {"01": "A courier in a red scarf.", "02": "A tall guard in grey mail and a dented helmet."}


def _describe(payload, note, images=None, version=None):
    n = payload["speaker"][-2:]
    if version == "bible-sf6":
        return {"label": f"the courier {n}", "full": FULLS[n]}
    picks = [{"candidate": c["id"], "ref": c["people"][0]["ref"] if c["people"] else None}
             for c in payload["candidates"]]  # fmt: skip
    return {"picks": picks, "label": f"the courier {n}", "full": FULLS[n]}


def _run(tmp_path, ask, grabber, evts, **kw):
    fr = frames.Frames(tmp_path / "source.mp4", grab=grabber.grab, crop=grabber.crop)
    return speaker_bible.run(_ch(tmp_path), tmp_path / "data", ask, "m:1", "d" * 64, config.defaults(),
                             evts=evts, frames=fr, **kw)  # fmt: skip


def _calls(tmp_path, evts, grabber=None, **kw):
    seen = []

    def ask(payload, note, images=None, version=None):
        seen.append((payload, note, images, version))
        return _describe(payload, note, images, version)

    doc = _run(tmp_path, ask, grabber or Grabber(), evts, **kw)
    return doc, seen


def test_a_geometry_speakers_call_has_crops_and_nothing_to_pick(tmp_path):
    g = Grabber()
    doc, seen = _calls(tmp_path, {"ch1-s002": _event()}, g)
    assert doc["skipped"] == []
    for payload, _, images, version in seen:
        assert version == "bible-sf6"
        assert "candidates" not in payload and images == [b"\xff\xd8crop"]
        assert payload["crops"] == len(images)
    assert g.full == [] and len(g.crops) == 2
    (t1, r1), (t2, r2) = sorted(g.crops)
    assert (t1, t2) == (103.0, 112.0)  # each line's middle, inside its shot
    # Ilse is centred in her shot, Bram in his: both crops are centred, with the 30% margin and no more
    for r in (r1, r2):
        assert (r[0] + r[2]) / 2 == pytest.approx(0.5, abs=0.02)
        assert 0.2 <= r[3] - r[1] <= 1.0 and r[0] >= 0 and r[2] <= 1


def test_the_entitys_appearances_are_the_geometry_shots_and_the_answers_file_marks_via_geometry(
    tmp_path,
):
    answers: dict = {}
    doc, _ = _calls(tmp_path, {"ch1-s002": _event()}, answers=answers)
    ilse, bram = doc["entities"]
    assert ilse["appearances"] == [{"scene": "ch1-s002", "shots": [2]}] and ilse["seen"]
    assert bram["appearances"] == [{"scene": "ch1-s002", "shots": [5]}]
    for rec in answers.values():
        assert rec["outcome"] == "accepted" and rec["via"] == "geometry"
        assert rec["answer"]["picks"] and all(
            p["ref"] is None and p["via"] == "geometry" for p in rec["answer"]["picks"]
        )
        assert set(rec["answer"]) == {"picks", "label", "full"}
    json.dumps(answers)  # writable


def _ilse_only_event():
    # Bram is not in frame in Ilse's camera and the second camera never starts: only Ilse has a box
    return evt.parse(build_evt(
        [(1, PERSON, 7), (2, PERSON, 8)],
        [cmd("MSD_", 0, 1, place(0, 0, 0)), cmd("MSD_", 0, 2, place(1000, 0, 0)), cmd("Msg_", 60),
         cmd("Msg_", 330), cmd("CSD_", 0, data=CAM_ILSE)],
    ))  # fmt: skip


def test_a_speaker_with_no_geometry_candidate_gets_a_place_me_card_and_no_model_call(tmp_path):
    g, answers = Grabber(), {}
    doc, seen = _calls(tmp_path, {"ch1-s002": _ilse_only_event()}, g, answers=answers)
    assert [p["speaker"] for p, _, _, _ in seen] == ["spk-01"]  # Ilse only: nothing asked for Bram
    assert g.full == [] and len(g.crops) == 1  # no whole-frame grab either
    ilse, bram = doc["entities"]
    assert ilse["label"] and "needs_place" not in ilse
    assert (bram["label"], bram["full"], bram["seen"], bram["needs_place"]) == ("", "", True, True)
    assert bram["candidates"] == [
        {"scene": "ch1-s002", "shot": 5, "line": bram["candidates"][0]["line"], "t": 112.0}
    ]
    assert bram["appearances"] == [{"scene": "ch1-s002", "shots": [5]}]
    assert answers["char-02"]["outcome"] == "needs_place" and answers["char-02"]["answer"] is None
    assert doc["skipped"] == []


def test_without_event_data_every_speaker_needs_placing_and_nothing_is_asked(tmp_path):
    g = Grabber()
    doc, seen = _calls(tmp_path, None, g)
    assert seen == [] and g.crops == [] and g.full == []
    assert [e["needs_place"] for e in doc["entities"]] == [True, True]


def test_the_sf5_pick_is_still_there_when_asked_for(tmp_path):
    g = Grabber()
    _, seen = _calls(tmp_path, None, g, pick=True)
    assert all(v is None and "candidates" in p for p, _, _, v in seen) and g.crops == []


def test_the_others_and_the_glossary_reach_the_geometry_call(tmp_path):
    lore = [{"id": "g1", "looks": "small", "misread": ["ears are ears"], "lookalike": True}]
    _, seen = _calls(tmp_path, {"ch1-s002": _event()}, lore=lore)
    first, second = (p for p, *_ in seen)
    assert first["others"] == [] and first["glossary"] == lore
    assert second["others"] == [{"label": "the courier 01", "full": FULLS["01"]}]
    assert second["box"] is None and "Bram" not in str(
        second
    )  # Bram's box is his name: never shown


def test_the_copy_rule_still_applies_to_a_geometry_description(tmp_path):
    def ask(payload, note, images=None, version=None):
        return {
            "label": f"the courier {payload['speaker'][-2:]}",
            "full": FULLS["01"],
        }  # both say the same

    doc = _run(tmp_path, ask, Grabber(), {"ch1-s002": _event()})
    assert [s.get("codes") for s in doc["skipped"]] == [
        ["copied"]
    ]  # the second speaker repeats the first


def test_a_located_speakers_middling_likeness_to_an_earlier_card_is_not_a_copy_in_a_run(
    tmp_path, monkeypatch
):
    # ch1, 2026-12-05: the same text passed one run and was "copied" the next, when the earlier card came out more
    # generic (0.52 alike). A located speaker is described from a crop of one person: only a real copy counts.
    # Pass 1's text for the person at the box was as vague as ch1's, so the picked-speaker rule would flag it.
    monkeypatch.setattr(speaker_bible, "people_at", lambda people, box: ["a person"])
    texts = {"01": "A man with dark hair, wearing a red tunic and dark trousers, holding a blue object.",
             "02": "A man wearing a dark pinstripe shirt and dark trousers, sitting on a stone ledge."}  # fmt: skip

    def ask(payload, note, images=None, version=None):
        n = payload["speaker"][-2:]
        return {"label": f"the courier {n}", "full": texts[n]}

    doc = _run(tmp_path, ask, Grabber(), {"ch1-s002": _event()})
    assert doc["skipped"] == [] and [e["full"] for e in doc["entities"]] == [
        texts["01"],
        texts["02"],
    ]


def test_the_copy_rules_picked_text_comes_from_the_person_at_the_boxs_position(tmp_path):
    left = {"appearance": "a courier in a red scarf", "position": "left of the frame", "doing": "d"}
    right = {"appearance": "a guard in grey mail", "position": "Right side", "doing": "d"}
    assert speaker_bible.people_at([left, right], (0.1, 0.2, 0.3, 0.9)) == [
        "a courier in a red scarf"
    ]
    assert speaker_bible.people_at([left, right], (0.7, 0.2, 0.9, 0.9)) == ["a guard in grey mail"]
    assert (
        speaker_bible.people_at([left, right], (0.45, 0.2, 0.55, 0.9)) == []
    )  # nobody at the centre
    assert speaker_bible.people_at([left, left], (0.1, 0.2, 0.3, 0.9)) == []  # two there: ambiguous


def test_crops_are_gone_after_the_run_and_also_after_a_failed_call(tmp_path, monkeypatch):
    from fleet_worker.loop import JobFailed

    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    g = Grabber()
    _calls(tmp_path, {"ch1-s002": _event()}, g)
    assert (
        g.crops and g.paths and all(p.parent.parent == scratch for p in g.paths)
    )  # inside a temp dir under the temp root
    assert not list(scratch.rglob("*"))

    def ask(payload, note, images=None, version=None):
        raise JobFailed("model_error", "boom", retryable=False)

    with pytest.raises(JobFailed):
        _run(tmp_path, ask, Grabber(), {"ch1-s002": _event()})
    assert not list(scratch.rglob("*"))


def test_a_geometry_answer_with_picks_or_a_missing_field_is_repaired(tmp_path):
    seen = []

    def ask(payload, note, images=None, version=None):
        seen.append(note)
        if payload["speaker"] == "spk-01" and not note:
            return {"label": "the courier 01"}  # no "full"
        return _describe(payload, note, images, version)

    doc = _run(tmp_path, ask, Grabber(), {"ch1-s002": _event()})
    assert doc["skipped"] == [] and any("schema" in n for n in seen)


def test_a_geometry_speaker_over_the_budget_is_skipped_without_a_call(tmp_path, monkeypatch):
    monkeypatch.setattr(bundle, "IMAGE_TOKENS", 100_000)
    asked = []

    def ask(payload, note, images=None, version=None):
        asked.append(1)
        return _describe(payload, note, images, version)

    with pytest.raises(speaker_bible.BibleError):
        _run(tmp_path, ask, Grabber(), {"ch1-s002": _event()})
    assert not asked
