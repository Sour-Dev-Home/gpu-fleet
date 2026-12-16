"""ADR 0075: a character confirmed in an earlier chapter keeps that description in the next chapter's cast draft, and
pass 2 does not introduce them again. Invented data only; the fixtures' chapter is ch1, so the earlier one is ch0."""

import json

import pytest
from fleet_worker.pass2 import bundle, config, frames, speaker_bible
from pass2_fixtures import make_chapter, write

CFG = config.defaults()
SCARF = "A courier in a red scarf."


def person(speaker="Ilse", label="the courier", full=SCARF, seen=True, scene="ch0-s001", **more):
    return {"id": "char-01", "kind": "character", "label": label, "full": full, "speaker": speaker,
            "first": {"scene": scene, "shot": 1}, "seen": seen,
            "appearances": [{"scene": scene, "shots": [1]}] if seen else [], **more}  # fmt: skip


def earlier(tmp_path, *entities, chapter="ch0"):
    write(tmp_path / "data" / chapter / "bible.json",
          {"schema": "bible-v1", "chapter": chapter, "entities": list(entities)})  # fmt: skip


def load(tmp_path, bible=True):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=bible)
    return bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table", need_bible=bible)


def courier(tmp_path):
    inp = bundle.build_scene(load(tmp_path), tmp_path / "data", "ch1-s002", CFG, 15.0)
    return inp.bundle["bible"][0]


def draft(tmp_path, ch=None, **kw):
    asked, answers = [], {}

    def ask(payload, note, images=None, version=None):
        asked.append(payload)
        picks = [{"candidate": c["id"], "ref": None} for c in payload["candidates"]]
        return {"picks": picks, "label": "the guard", "full": "A tall guard in grey mail."}

    doc = speaker_bible.run(ch or load(tmp_path, bible=False), tmp_path / "data", ask, "m:1", "d" * 64, CFG,
                            answers=answers, **kw)  # fmt: skip
    return {e["speaker"]: e for e in doc["entities"]}, asked, answers


# --- pass 2 ---


def test_a_character_from_an_earlier_chapter_is_not_introduced_again(tmp_path):
    earlier(tmp_path, person())
    got = courier(tmp_path)
    assert got["first_here"] is False and got["first_entry"] is None


@pytest.mark.parametrize(
    "known",
    [
        person(full="A courier in a blue coat."),  # edited since: a new look is described
        person(seen=False),  # only heard there: nobody described them to the player
        person(speaker="Cato"),  # someone else with the same words
    ],
)
def test_a_new_look_or_someone_not_shown_before_is_introduced(tmp_path, known):
    earlier(tmp_path, known)
    got = courier(tmp_path)
    assert got["first_here"] is True and got["first_entry"] == "box:demo_002:3"


def test_a_later_chapter_does_not_count_as_earlier(tmp_path):
    earlier(tmp_path, person(scene="ch10-s001"), chapter="ch10")
    assert courier(tmp_path)["first_here"] is True


def test_an_earlier_bible_whose_draft_changed_is_not_confirmed_and_does_not_count(tmp_path):
    earlier(tmp_path, person())
    write(tmp_path / "data" / "ch0" / "bible.draft.json", {"entities": []})
    assert courier(tmp_path)["first_here"] is True


def test_a_damaged_earlier_bible_is_named(tmp_path):
    (tmp_path / "data" / "ch0").mkdir(parents=True)
    (tmp_path / "data" / "ch0" / "bible.json").write_text("{", encoding="utf-8")
    with pytest.raises(bundle.ChapterError, match="ch0"):
        load(tmp_path)


# --- the cast draft ---


def test_the_draft_keeps_the_confirmed_text_and_asks_only_about_new_speakers(tmp_path):
    earlier(tmp_path, person())
    got, asked, answers = draft(tmp_path)
    assert (got["Ilse"]["label"], got["Ilse"]["full"]) == ("the courier", SCARF)
    assert got["Ilse"]["appearances"] == [{"scene": "ch1-s002", "shots": [2]}]  # this chapter's
    assert [p["speaker"] for p in asked] == ["spk-02"]
    assert asked[0]["others"] == [
        {"label": "the courier", "full": SCARF}
    ]  # ruled out from the start
    assert answers["char-01"]["outcome"] == "carried" and answers["char-01"]["from"] == "ch0"


def test_a_carried_speaker_needs_no_click_when_code_cannot_locate_them(tmp_path):
    earlier(tmp_path, person())
    fr = frames.Frames(tmp_path / "v.mp4", grab=lambda *a, **k: None, crop=lambda *a, **k: None)
    got, asked, _ = draft(tmp_path, frames=fr)
    assert asked == []
    assert "needs_place" not in got["Ilse"] and got["Ilse"]["seen"] is True
    assert got["Bram"]["needs_place"] is True


def test_the_latest_chapter_that_describes_a_speaker_wins(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    for src, dst in (("ch1", "ch12"),):  # the same chapter under a later id: 12 follows 9, not 1
        (tmp_path / "data" / src).rename(tmp_path / "data" / dst)
    earlier(tmp_path, person(full="A courier in an old coat."), chapter="ch2")
    earlier(tmp_path, person(full="A courier in a new coat."), chapter="ch9")
    earlier(tmp_path, person(label="", full="", seen=False), chapter="ch10")  # left blank there
    ch = bundle.load_chapter(tmp_path / "data", "ch12", tmp_path / "table", need_bible=False)
    got, _, answers = draft(tmp_path, ch)
    assert got["Ilse"]["full"] == "A courier in a new coat." and answers["char-01"]["from"] == "ch9"


def test_carried_text_that_breaks_this_chapters_rules_is_described_anew(tmp_path):
    earlier(tmp_path, person(full="A courier who walks beside Bram."))  # Bram is not revealed here
    got, asked, _ = draft(tmp_path)
    assert "Bram" not in json.dumps(got["Ilse"]["full"])
    assert {p["speaker"] for p in asked} == {"spk-01", "spk-02"}


def test_the_drafts_input_hash_follows_the_carried_text(tmp_path):
    def sha(full):
        earlier(tmp_path, person(full=full))
        ch = load(tmp_path, bible=False)
        doc = speaker_bible.run(ch, tmp_path / "data", lambda p, n: {
            "picks": [{"candidate": c["id"], "ref": None} for c in p["candidates"]],
            "label": "the guard", "full": "A tall guard in grey mail."}, "m:1", "d" * 64, CFG)  # fmt: skip
        return doc["inputs_sha256"]

    assert sha(SCARF) != sha("A courier in a blue coat.")


def test_a_first_chapter_is_unchanged(tmp_path):
    ch = load(tmp_path)
    assert ch.earlier == []
    assert courier(tmp_path)["first_here"] is True


# --- what the independent review found ---


def _names(tmp_path, **boxes):
    """This chapter's name boxes, changed on disk after make_chapter."""
    path = tmp_path / "data" / "ch1" / "names.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    for sp in doc["speakers"]:
        sp["box"] = boxes.get(sp["speaker"], sp["box"])
    write(path, doc)
    return bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table", need_bible=False)


def test_a_confirmed_label_is_not_replaced_by_this_chapters_role_box(tmp_path):
    earlier(tmp_path, person(label="the messenger"))
    load(tmp_path, bible=False)
    got, _, _ = draft(tmp_path, _names(tmp_path, Ilse="Aged Lord"))
    assert got["Ilse"]["label"] == "the messenger"


def test_the_protagonists_fixed_label_still_wins(tmp_path):
    earlier(tmp_path, person(label="the messenger"))
    load(tmp_path, bible=False)
    got, _, _ = draft(tmp_path, _names(tmp_path, Ilse="<HERO_NAME>"))
    assert got["Ilse"]["label"] == "the protagonist" and got["Ilse"]["full"] == SCARF


def test_a_character_merged_there_stays_one_character_here(tmp_path):
    # linked to Bram, with Ilse merged in: Bram leads although Ilse speaks first here
    earlier(tmp_path, person(speaker="Bram", also_speakers=["Ilse"]))
    got, asked, _ = draft(tmp_path)
    assert asked == [] and list(got) == ["Bram"]
    assert got["Bram"]["id"] == "char-02" and got["Bram"]["also_speakers"] == ["Ilse"]
    assert got["Bram"]["appearances"] == [{"scene": "ch1-s002", "shots": [2, 5]}]
    assert [c["shot"] for c in got["Bram"]["candidates"]] == [2, 5]


def test_a_merged_characters_other_name_is_not_introduced_again(tmp_path):
    earlier(tmp_path, person(speaker="Bram", also_speakers=["Ilse"]))
    assert courier(tmp_path)["first_here"] is False


def test_a_look_that_changes_back_is_introduced_again(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    (tmp_path / "data" / "ch1").rename(tmp_path / "data" / "ch12")
    earlier(tmp_path, person(), chapter="ch2")
    earlier(tmp_path, person(full="A courier in a blue coat."), chapter="ch3")

    def first_here():
        ch = bundle.load_chapter(tmp_path / "data", "ch12", tmp_path / "table")
        inp = bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)
        return inp.bundle["bible"][0]["first_here"]

    assert first_here() is True
    earlier(tmp_path, person(speaker="Cato"), chapter="ch3")  # ch3 does not show them: ch2 decides
    assert first_here() is False


def test_a_carried_speaker_is_offered_past_the_model_cap_but_at_most_one_shot_a_scene(
    tmp_path, monkeypatch
):
    earlier(tmp_path, person())
    ch, limits, real = load(tmp_path, bible=False), [], speaker_bible.cast

    def spy(ch, data, limit, evts=None):
        limits.append(limit)
        return real(ch, data, limit, evts)

    monkeypatch.setattr(speaker_bible, "cast", spy)
    monkeypatch.setitem(CFG, "bible_candidates", 0)
    got, _, _ = draft(tmp_path, ch)
    assert limits[:2] == [0, len(ch.scenes)]  # the model's cap, then one shot for each scene
    assert got["Ilse"]["appearances"] == [{"scene": "ch1-s002", "shots": [2]}]


def test_only_the_shots_where_the_event_data_locates_them_are_proposed(tmp_path, monkeypatch):
    earlier(tmp_path, person())
    ch = load(tmp_path, bible=False)
    ch.lines.append({**ch.lines[0], "order": 5, "t": 106.6, "end": 107.0})  # a second shot, 4
    ch.rows.append({**ch.rows[0], "order": 5})
    monkeypatch.setattr(speaker_bible, "geometry_boxes", lambda ch, e, shots, evts: [
        (0.1, 0.1, 0.4, 0.9) if c["shot"] == 4 else None for c in e["candidates"]])  # fmt: skip
    got, _, _ = draft(tmp_path, ch)
    assert got["Ilse"]["appearances"] == [{"scene": "ch1-s002", "shots": [4]}]
    assert [c["shot"] for c in got["Ilse"]["candidates"]] == [2, 4]  # the other can be added


def test_a_carried_character_is_ruled_out_even_when_they_speak_last(tmp_path):
    earlier(tmp_path, person(speaker="Bram"))
    _, asked, _ = draft(tmp_path)
    assert [p["speaker"] for p in asked] == ["spk-01"]
    assert asked[0]["others"] == [{"label": "the courier", "full": SCARF}]


def test_a_name_written_in_another_case_is_the_same_speaker(tmp_path):
    earlier(tmp_path, person(speaker="ILSE"))
    got, asked, _ = draft(tmp_path)
    assert got["Ilse"]["full"] == SCARF and [p["speaker"] for p in asked] == ["spk-02"]


@pytest.mark.parametrize(
    "entities",
    [None, {}, ["x"], [person(full=None)], [person(speaker=3)], [person(also_speakers=None)],
     [{**person(), "appearances": None}]],
)  # fmt: skip
def test_an_earlier_bible_of_the_wrong_shape_is_named(tmp_path, entities):
    write(tmp_path / "data" / "ch0" / "bible.json", {"entities": entities})
    with pytest.raises(bundle.ChapterError, match="ch0"):
        load(tmp_path)
