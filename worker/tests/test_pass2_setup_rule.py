"""ADR 0115: a card's or an orientation's `full` is the setup only, at most two sentences (a `setup` problem, asked once in
the repair and then flagged), and a movie cue is no longer checked against its gap. Invented data only. The rules also
run against fleet_review in review/tests/test_pass2rules_setup.py."""

import json
from pathlib import Path

import pytest
from fleet_worker.pass2 import config, rules, run

GOLDEN = Path(__file__).parents[2] / "review" / "tests" / "golden" / "pass2v2"
THREE = "Ilse waits at the quay. Bram arrives by boat. They leave together."
TWO = "Ilse waits at the quay. Bram arrives by boat."


def case(name: str) -> dict:
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


def problems(c: dict, kind: str | None = None, **edit) -> list[dict]:
    answer = {"entries": [{**e, **edit.get(e["id"], {})} for e in c["answer"]["entries"]]}
    return rules.validate_answer(answer, kind or c["kind"], c["skeleton"], rules.Checks(**c["checks"]),
                                 {**config.defaults(), **c["config"]})  # fmt: skip


def setups(got: list[dict]) -> list[dict]:
    return [p for p in got if p["code"] == "setup"]


def test_a_movie_card_of_three_sentences_is_a_setup_problem_of_numbers_only():
    got = setups(problems(case("validate-v2-movie-valid.json"), card={"full": THREE}))
    assert [(p["path"], p["message"]) for p in got] == [
        ("$.entries[0].full", "card full is 3 sentences; at most 2")
    ]
    assert "Ilse" not in got[0]["message"]  # ids and numbers, never the text


def test_two_sentences_pass_with_or_without_a_trailing_mark_and_the_brief_is_not_counted():
    c = case("validate-v2-movie-valid.json")
    assert not setups(problems(c, card={"full": TWO}))
    assert not setups(problems(c, card={"full": TWO.rstrip(".")}))
    assert not setups(problems(c, card={"brief": THREE}))  # only `full` is counted


@pytest.mark.parametrize("text, n", [("One. Two! Three?", 3), ("One.  Two.\nThree", 3), ("One... Two. Three", 3),
                                     ("One. Two.", 2), ("One.", 1), ("A line with no end", 1)])  # fmt: skip
def test_sentences_end_at_a_dot_bang_or_question_mark_followed_by_space_or_the_end(text, n):
    assert rules.sentence_count(text) == n


@pytest.mark.parametrize("text, n", [
    ("He says \"Go.\" Then he leaves. Rain.", 3),
    ("(She waits.) He leaves.", 2),
    ("Wait... he is here. Rain.", 2),
    ("Wait\u2026 he is here. Rain.", 2),
    ("Wait\u2026 He is here.", 2),
    ("Mr. Kim waits at the gate. Rain falls.", 2),
    ("Dr. A meets St. B. They nod.", 2),
    ("Mrs. A and Ms. B meet. Go.", 2),
])  # fmt: skip
def test_a_closing_quote_ends_a_sentence_and_an_ellipsis_or_a_title_does_not(text, n):
    assert rules.sentence_count(text) == n


def test_a_dot_inside_a_word_or_a_number_is_not_a_sentence_end():
    assert rules.sentence_count("It is 3.5 metres to the e.g.quay. Done.") == 2


def test_the_recap_and_a_cue_may_run_long_only_the_card_is_held_to_two_sentences():
    c = case("validate-v2-movie-valid.json")
    assert not setups(problems(c, recap={"full": THREE}, **{"silent:1": {"full": THREE}}))


def test_an_orientation_is_held_to_two_sentences_and_a_box_is_not():
    c = case("validate-v2-valid.json")
    assert c["kind"] == "evt"
    first = c["answer"]["entries"][0]["id"]
    got = setups(problems(c, **{first: {"full": THREE}}))
    assert [p["message"] for p in got] == [f"{first} full is 3 sentences; at most 2"]
    other = next(e["id"] for e in c["skeleton"] if e["type"] == "box")
    assert not setups(problems(c, **{other: {"full": THREE}}))


def test_setup_is_asked_once_in_the_repair_then_flagged_never_a_failure():
    assert "setup" in run.FLAG_AFTER_REPAIR and "setup" not in run.SOFT


def test_a_movie_cue_over_its_old_gap_is_no_longer_a_problem():
    c = case("validate-v2-movie-fragment.json")
    sk = [{**e, "fits_chars": 5} if e["type"] == "silent" else e for e in c["skeleton"]]
    got = rules.validate_answer(
        c["answer"], "movie", sk, rules.Checks(**c["checks"]), {**config.defaults(), **c["config"]}
    )
    assert not [p for p in got if p["code"] == "fits"]
    assert "fits" not in run.FLAG_AFTER_REPAIR


def test_a_movie_cue_that_is_a_fragment_is_still_a_problem():
    c = case("validate-v2-movie-fragment.json")
    assert [p["code"] for p in problems(c) if p["code"] == "fragment"]


# ADR 0115 (round 2): a movie cue's brief is one or two short sentences
CUE3 = "Ilse waits at the quay. Bram arrives by boat. They leave together."
CUE2 = "Ilse waits at the quay. Bram arrives by boat."


def _codes(got: list[dict], code: str) -> list[dict]:
    return [p for p in got if p["code"] == code]


def test_a_movie_cue_of_three_sentences_is_a_cue_sentences_problem_of_numbers_only():
    got = _codes(
        problems(case("validate-v2-movie-valid.json"), **{"silent:1": {"brief": CUE3}}),
        "cue-sentences",
    )
    assert [(p["path"], p["message"]) for p in got] == [
        ("$.entries[1].brief", "silent:1 brief is 3 sentences; at most 2")
    ]
    assert "Ilse" not in got[0]["message"]


def test_a_movie_cue_of_two_sentences_passes_and_an_event_scene_is_not_held_to_it():
    c = case("validate-v2-movie-valid.json")
    assert not _codes(problems(c, **{"silent:1": {"brief": CUE2}}), "cue-sentences")
    e = case("validate-v2-valid.json")
    sid = next((x["id"] for x in e["skeleton"] if x["type"] == "silent"), None)
    if sid:
        assert not _codes(problems(e, **{sid: {"brief": CUE3}}), "cue-sentences")


def test_cue_sentences_is_asked_once_then_flagged_never_a_failure():
    assert "cue-sentences" in run.FLAG_AFTER_REPAIR and "cue-sentences" not in run.SOFT


def test_a_short_sentence_among_two_makes_the_cue_a_fragment():
    c = case("validate-v2-movie-valid.json")
    assert _codes(
        problems(c, **{"silent:1": {"brief": "Ilse waits at the quay. Rain."}}), "fragment"
    )
    assert not _codes(problems(c, **{"silent:1": {"brief": CUE2}}), "fragment")


def test_sentences_splits_like_sentence_count():
    assert rules.sentences('He says "Go." Mr. Kim leaves. Rain') == [
        'He says "Go."',
        "Mr. Kim leaves.",
        "Rain",
    ]
    assert len(rules.sentences(CUE3)) == rules.sentence_count(CUE3) == 3
