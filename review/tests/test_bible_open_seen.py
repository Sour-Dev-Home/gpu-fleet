"""ADR 0116: a scene whose cast has open on-screen suggestions is flagged, and its card is not exported. Invented ids."""

from fleet_review import bible

SPEAKS = {"id": "char-01", "label": "x", "appearances": [{"scene": "ch1-s002", "shots": [2]}]}
SUG = [
    {"scene": "ch1-s002", "shots": [2, 3], "level": "likely"}
]  # char-01 speaks here, is silent in shot 3 too
ENT = {**SPEAKS, "seen_suggestions": SUG}
ORDER = ["ch1-s001", "ch1-s002"]


def confirmed(answers):
    return bible.with_seen([ENT], answers, ORDER)


def test_a_speaking_person_with_an_unanswered_suggestion_is_open():
    got = bible.open_seen([ENT], {}, confirmed({}))
    assert got == {"ch1-s002": [("char-01", bible.UNANSWERED)]}


def test_a_stale_answer_whose_shots_grew_is_open_again():
    # current_seen already drops it; the open check sees no answer
    assert bible.open_seen([ENT], {}, confirmed({"char-01": {"ch1-s002": True}})) == {
        "ch1-s002": [("char-01", bible.UNANSWERED)]
    }


def test_accepted_but_not_confirmed_is_open():
    got = bible.open_seen([ENT], {"char-01": {"ch1-s002": True}}, confirmed({}))
    assert got == {"ch1-s002": [("char-01", bible.UNCONFIRMED)]}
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
    assert got == {"ch1-s002": [("char-01", bible.UNCONFIRMED)]}


def test_an_accept_that_adds_no_seen_shot_needs_no_confirmation():
    ent = {**SPEAKS, "seen_suggestions": [{"scene": "ch1-s002", "shots": [2], "level": "likely"}]}
    a = {"char-01": {"ch1-s002": True}}
    assert bible.open_seen([ent], a, bible.with_seen([ent], {}, ORDER)) == {}
