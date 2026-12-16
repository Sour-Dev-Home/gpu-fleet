"""ADR 0075: a character confirmed in an earlier chapter keeps that description in the next chapter's cast draft, and
pass 2 does not introduce them again. Invented data only; the fixtures' chapter is ch1, so the earlier one is ch0."""

import json
import shutil
from types import SimpleNamespace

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


@pytest.mark.parametrize("located, proposed", [({4}, [4]), (set(), [2])])
def test_the_cap_never_drops_a_scene_or_the_shot_the_event_data_located(
    tmp_path, monkeypatch, located, proposed
):
    earlier(tmp_path, person())
    ch = load(tmp_path, bible=False)
    ch.lines.append({**ch.lines[0], "order": 5, "t": 106.6, "end": 107.0})  # Ilse's second shot, 4
    ch.rows.append({**ch.rows[0], "order": 5})
    monkeypatch.setitem(CFG, "bible_candidates", 0)  # so the limit is one shot for this one scene
    monkeypatch.setattr(speaker_bible, "geometry_boxes", lambda ch, e, shots, evts: [
        (0.1, 0.1, 0.4, 0.9) if c["shot"] in located else None for c in e["candidates"]])  # fmt: skip
    got, _, _ = draft(tmp_path, ch)
    assert got["Ilse"]["appearances"] == [{"scene": "ch1-s002", "shots": proposed}]
    assert set(proposed) <= {c["shot"] for c in got["Ilse"]["candidates"]}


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


# --- what the second review found ---


def _second_scene(tmp_path):
    """ch1 with a second scene, a movie 100 s later holding the same two lines."""
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    data = tmp_path / "data"
    shutil.copytree(data / "ch1-s002", data / "ch1-s003")
    path = data / "ch1-s003" / "manifest.tsv"
    head, *rows = [x.split("\t") for x in path.read_text(encoding="utf-8").splitlines()]
    late = [[r[0], r[1], f"{float(r[2]) + 100:.3f}", *r[3:]] for r in rows]
    path.write_text("\n".join("\t".join(r) for r in [head, *late]) + "\n", encoding="utf-8")
    borders = json.loads((data / "ch1" / "borders.confirmed.json").read_text(encoding="utf-8"))
    movie = {
        "scene": "ch1-s003",
        "event": "demo_002",
        "start": 200.0,
        "end": 215.0,
        "kind": "movie",
    }
    borders["scenes"].append(movie)
    write(data / "ch1" / "borders.confirmed.json", borders)
    lines = json.loads((data / "ch1" / "lines.json").read_text(encoding="utf-8"))["lines"]
    lines += [{**x, "scene": "ch1-s003", "t": x["t"] + 100, "end": x["end"] + 100} for x in lines]
    write(data / "ch1" / "lines.json", {"lines": lines})
    return bundle.load_chapter(data, "ch1", tmp_path / "table", need_bible=False)


def test_a_scene_without_event_data_keeps_its_shots_when_another_scene_is_located(
    tmp_path, monkeypatch
):
    earlier(tmp_path, person())
    ch = _second_scene(tmp_path)
    monkeypatch.setattr(speaker_bible, "geometry_boxes", lambda ch, e, shots, evts: [
        (0.1, 0.1, 0.4, 0.9) if c["scene"] == "ch1-s002" else None for c in e["candidates"]])  # fmt: skip
    got, _, _ = draft(tmp_path, ch)
    assert got["Ilse"]["appearances"] == [{"scene": "ch1-s002", "shots": [2]},
                                          {"scene": "ch1-s003", "shots": [2]}]  # fmt: skip


def _as_ch12(tmp_path, bible=False):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=bible)
    (tmp_path / "data" / "ch1").rename(tmp_path / "data" / "ch12")
    return lambda: bundle.load_chapter(
        tmp_path / "data", "ch12", tmp_path / "table", need_bible=bible
    )


def test_a_merge_lasts_through_a_chapter_where_only_one_of_the_names_speaks(tmp_path):
    ch = _as_ch12(tmp_path)
    earlier(tmp_path, person(speaker="Bram", also_speakers=["Ilse"]), chapter="ch2")
    earlier(tmp_path, person(label="the rider", full="A rider in a blue coat."), chapter="ch3")
    got, asked, _ = draft(tmp_path, ch())
    assert asked == [] and list(got) == ["Ilse"]
    assert got["Ilse"]["also_speakers"] == ["Bram"] and got["Ilse"]["label"] == "the rider"


def test_names_a_later_chapter_split_stay_split(tmp_path):
    ch = _as_ch12(tmp_path)
    earlier(tmp_path, person(speaker="Bram", also_speakers=["Ilse"]), chapter="ch2")
    guard = person(speaker="Bram", label="the guard", full="A tall guard in grey mail.")
    earlier(tmp_path, person(), guard, chapter="ch3")
    got, asked, _ = draft(tmp_path, ch())
    assert asked == [] and {w: e["label"] for w, e in got.items()} == {"Ilse": "the courier", "Bram": "the guard"}  # fmt: skip
    assert not any("also_speakers" in e for e in got.values())


def test_pass_2_follows_a_merge_to_the_look_last_shown(tmp_path):
    ch = _as_ch12(tmp_path, bible=True)  # this chapter's card is Ilse's, in the red scarf
    earlier(tmp_path, person(speaker="Bram", also_speakers=["Ilse"]), chapter="ch2")
    earlier(tmp_path, person(speaker="Bram", full="A courier in a blue coat."), chapter="ch3")
    inp = bundle.build_scene(ch(), tmp_path / "data", "ch1-s002", CFG, 15.0)
    assert inp.bundle["bible"][0]["first_here"] is True


def test_the_event_data_narrows_a_carried_speakers_shots_without_frames_too(tmp_path, monkeypatch):
    earlier(tmp_path, person())
    given = []
    monkeypatch.setattr(speaker_bible, "stage_facts", lambda *a: None)
    real = speaker_bible.cast
    monkeypatch.setattr(speaker_bible, "cast", lambda ch, d, n, evts=None: given.append(evts) or real(ch, d, n))  # fmt: skip
    monkeypatch.setattr(speaker_bible, "geometry_boxes", lambda ch, e, shots, evts: [None] * len(e["candidates"]))  # fmt: skip
    evts = {"ch1-s002": object()}
    draft(tmp_path, evts=evts)
    assert given[:2] == [evts, evts]


def test_a_merged_character_gets_the_seen_suggestions_of_every_name(tmp_path, monkeypatch):
    earlier(tmp_path, person(speaker="Bram", also_speakers=["Ilse"]))
    ch = load(tmp_path, bible=False)
    sugs = {"Ilse": [{"scene": "ch1-s002", "shots": [3], "level": "likely"}],
            "Bram": [{"scene": "ch1-s002", "shots": [1], "level": "possible"}]}  # fmt: skip
    monkeypatch.setattr(speaker_bible, "stage_facts", lambda *a: {"ch1-s002": {}})
    monkeypatch.setattr(speaker_bible, "chapter_seen", lambda *a: sugs)
    monkeypatch.setattr(speaker_bible, "geometry_boxes", lambda ch, e, shots, evts: [None] * len(e["candidates"]))  # fmt: skip
    monkeypatch.setattr(speaker_bible, "cast", lambda ch, d, n, evts=None, real=speaker_bible.cast: real(ch, d, n))  # fmt: skip
    evts, both = {"ch1-s002": object()}, [{"scene": "ch1-s002", "shots": [1, 3], "level": "likely"}]
    got, _, _ = draft(tmp_path, ch, evts=evts)
    assert got["Bram"]["seen_suggestions"] == both
    beside = speaker_bible.seen_beside(ch, tmp_path / "data", {"entities": [got["Bram"]]}, evts)
    assert beside == {got["Bram"]["id"]: both}


@pytest.mark.parametrize("text", ["[1]", '{"a": 1}', "[" * 200_000])
def test_a_damaged_earlier_bible_is_named_even_with_a_draft_beside_it(tmp_path, text):
    write(tmp_path / "data" / "ch0" / "bible.draft.json", {"entities": []})
    (tmp_path / "data" / "ch0" / "bible.json").write_text(text, encoding="utf-8")
    with pytest.raises(bundle.ChapterError, match="ch0"):
        load(tmp_path)


def test_confirmed_text_that_cannot_carry_says_why_without_the_text(tmp_path, capsys):
    earlier(tmp_path, person(full="A courier who walks beside Bram."))
    draft(tmp_path)
    err = capsys.readouterr().err
    assert "char-01: not carried from ch0" in err and "name" in err and "beside" not in err


def _history(*chapters):
    """A chapter whose earlier ones hold these cards, oldest first, each card a string of one-letter names."""
    cards = [(f"ch{n}", [{"speaker": c[0], "also_speakers": list(c[1:])} for c in row])
             for n, row in enumerate(chapters, 1)]  # fmt: skip
    return SimpleNamespace(earlier=cards)


@pytest.mark.parametrize(
    "chapters, people",
    [
        ((["ab"], ["ac"], ["b", "a"]), {"a": "ac", "b": "b", "c": "ac"}),  # split after both merges
        ((["ab"], ["ac"], ["a", "b"]), {"a": "ac", "b": "b", "c": "ac"}),  # whatever the card order
        ((["ab"], ["ac"], ["c"]), {"a": "abc", "b": "abc", "c": "abc"}),  # one person, three names
        ((["ab"], ["d"], ["bc"]), {"a": "abc", "b": "abc", "c": "abc", "d": "d"}),
        ((["a", "b"], ["ab"]), {"a": "ab", "b": "ab"}),  # merged after a split
        ((["bc"], ["ac"], ["a", "b"]), {"a": "ac", "b": "b", "c": "ac"}),  # a clash: the newest merge wins
    ],
)  # fmt: skip
def test_who_is_one_person_is_the_same_whichever_name_is_asked(chapters, people):
    ch = _history(*chapters)
    assert {w: "".join(sorted(bundle.same_person(ch, {w}))) for w in people} == people
