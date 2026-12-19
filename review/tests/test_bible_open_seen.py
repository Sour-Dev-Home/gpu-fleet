"""ADR 0116: a scene whose cast has open on-screen suggestions is flagged, and its card is not exported. Invented ids."""

from fleet_review import bible

SPEAKS = {
    "id": "char-01",
    "label": "x",
    "speaker": "Protagonist",
    "appearances": [{"scene": "ch1-s002", "shots": [2]}],
}
SUG = [
    {"scene": "ch1-s002", "shots": [2, 3], "level": "likely"}
]  # char-01 speaks here, is silent in shot 3 too
ENT = {**SPEAKS, "seen_suggestions": SUG}
ORDER = ["ch1-s001", "ch1-s002"]


def confirmed(answers):
    return bible.with_seen([ENT], answers, ORDER)


def test_a_speaking_person_with_an_unanswered_suggestion_is_open():
    got = bible.open_seen([ENT], {}, confirmed({}))
    assert got == {"ch1-s002": [("char-01", bible.UNANSWERED, "Protagonist")]}


def test_a_suggestion_whose_every_shot_is_spoken_is_not_open():
    # the cast page lists no row for it (seen_rows: spoken wins), so nothing could ever answer it (found 2026-12-18)
    ent = {**SPEAKS, "seen_suggestions": [{"scene": "ch1-s002", "shots": [2], "level": "likely"}]}
    assert bible.seen_rows(ent, {}) == []
    assert bible.open_seen([ent], {}, bible.with_seen([ent], {}, ORDER)) == {}
    accepted = {
        "char-01": {"ch1-s002": True}
    }  # an answer saved before the row disappeared stays closed too
    assert bible.open_seen([ent], accepted, bible.with_seen([ent], accepted, ORDER)) == {}


def test_the_page_and_the_check_share_one_spoken_rule():
    # a bible.json-shaped card: its seen appearance must not count as spoken in either place
    ent = {**SPEAKS, "appearances": [{"scene": "ch1-s002", "shots": [2], "via": "spoken"},
                                     {"scene": "ch1-s002", "shots": [3], "via": "seen"}],
           "seen_suggestions": [{"scene": "ch1-s002", "shots": [3], "level": "likely"}]}  # fmt: skip
    assert [r["shots"] for r in bible.seen_rows(ent, {})] == [[3]]
    assert bible.open_seen([ent], {}, None) == {
        "ch1-s002": [("char-01", bible.UNANSWERED, "Protagonist")]
    }


def test_a_stale_answer_whose_shots_grew_is_open_again(store):
    ents = [
        {**ENT, "seen_suggestions": [{"scene": "ch1-s002", "shots": [2, 3, 4], "level": "likely"}]}
    ]
    store.add("ch1", bible.SEEN, "set", {"id": "char-01", "scene": "ch1-s002", "accept": True, "shots": [2, 3]},
              based_on="sha")  # answered when the suggestion had shots 2 and 3  # fmt: skip
    answers = bible.current_seen(store, "ch1", "sha", ents)
    assert answers == {}  # current_seen drops it
    assert bible.open_seen(ents, answers, None) == {
        "ch1-s002": [("char-01", bible.UNANSWERED, "Protagonist")]
    }


def test_a_card_with_no_speaker_name_falls_back_to_its_id():
    ent = {**ENT, "speaker": None}
    assert bible.open_seen([ent], {}, None)["ch1-s002"] == [
        ("char-01", bible.UNANSWERED, "char-01")
    ]


def test_the_reason_lines_name_the_speaker_and_say_what_to_do_never_the_label_or_text():
    items = [
        ("char-01", bible.UNANSWERED, "Protagonist"),
        ("char-02", bible.UNCONFIRMED, "Gallica"),
    ]
    lines = bible.open_lines("ch1-s002", items)
    assert lines == [
        "Answer who is on screen in ch1-s002: Protagonist.",
        "Answered in ch1-s002, now press Confirm bible: Gallica.",
    ]
    assert (
        "char-0" not in " ".join(lines)
        and bible.open_url("ch1", items) == "/chapter/ch1/bible#char-01"
    )


def test_accepted_but_not_confirmed_is_open():
    got = bible.open_seen([ENT], {"char-01": {"ch1-s002": True}}, confirmed({}))
    assert got == {"ch1-s002": [("char-01", bible.UNCONFIRMED, "Protagonist")]}
    assert (
        bible.open_seen([ENT], {"char-01": {"ch1-s002": True}}, None) == got
    )  # no bible.json for this draft


def test_accepted_and_confirmed_is_closed():
    a = {"char-01": {"ch1-s002": True}}
    assert bible.open_seen([ENT], a, confirmed(a)) == {}


def test_rejected_is_closed_when_the_confirmed_bible_has_no_seen_row():
    a = {"char-01": {"ch1-s002": False}}
    assert bible.open_seen([ENT], a, confirmed(a)) == {}


def test_rejected_after_a_confirmed_accept_is_open_until_confirmed_again():
    got = bible.open_seen(
        [ENT], {"char-01": {"ch1-s002": False}}, confirmed({"char-01": {"ch1-s002": True}})
    )
    assert got == {"ch1-s002": [("char-01", bible.UNCONFIRMED, "Protagonist")]}


def test_an_accept_that_adds_no_seen_shot_needs_no_confirmation():
    ent = {**SPEAKS, "seen_suggestions": [{"scene": "ch1-s002", "shots": [2], "level": "likely"}]}
    a = {"char-01": {"ch1-s002": True}}
    assert bible.open_seen([ent], a, bible.with_seen([ent], {}, ORDER)) == {}
