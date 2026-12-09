"""A token speaker's id is not a secret (ADR 0085 amendment, 2026-12-08): the review app's mirror of pass 2's guard
and its bible check give the same answer as the worker (worker/tests/test_pass2_token_speaker.py). The bible
requires the protagonist's label to be "the protagonist"; pass 2 must not call that word a name. Invented names."""

import json
from pathlib import Path

import pytest
from fleet_review import bible, pass2rules

GOLDEN = Path(__file__).parent / "golden" / "pass2v2"
HERO = {"speaker": "Protagonist", "box": "<HERO_NAME>", "forms": ["<HERO_NAME>"], "kind": "name",
        "known_from": {"scene": "ch1-s009", "order": 4}, "shown_from": None}  # fmt: skip
ILSE = {"speaker": "Ilse", "box": "???", "forms": [], "shown_from": None}
ROWS = [{"speakerName": "Protagonist"}, {"speakerName": "Ilse"}]


def test_a_token_speakers_id_said_in_its_stand_in_is_not_guarded():
    got = pass2rules.guarded_names(["Protagonist", "Ilse"], [HERO, ILSE])
    assert got == ["<HERO_NAME>", "Ilse"]


def test_a_default_name_on_a_token_row_stays_guarded():
    wren = {**HERO, "speaker": "Wren"}
    assert pass2rules.guarded_names(["Wren"], [wren]) == ["<HERO_NAME>", "Wren"]


def test_the_bible_and_pass2_guard_the_same_names():
    assert bible._guarded([HERO, ILSE], ROWS) == pass2rules.guarded_names(
        ["Protagonist", "Ilse"], [HERO, ILSE]
    )


CASES = [
    ("The protagonist steps into the square.", False),
    ("<HERO_NAME> steps into the square.", True),  # the typed name is still the secret
    ("Ilse steps into the square.", True),  # another speaker's id stays guarded
]


@pytest.mark.parametrize(("brief", "flagged"), CASES)
def test_pass2_lets_the_stand_in_through_before_the_reveal(brief, flagged):
    c = json.loads((GOLDEN / "validate-v2-valid.json").read_text(encoding="utf-8"))
    c["answer"]["entries"][0]["brief"] = brief
    guarded = pass2rules.guarded_names(["Protagonist", "Ilse"], [HERO, ILSE])
    # the orientation entry: nobody is shown yet
    checks = pass2rules.Checks(**{**c["checks"], "guarded": guarded})
    cfg = {**pass2rules.defaults(), **c["config"]}
    got = pass2rules.validate_answer(c["answer"], c["kind"], c["skeleton"], checks, cfg)
    assert ("name" in [p["code"] for p in got]) is flagged


@pytest.mark.parametrize(("full", "flagged"), CASES)
def test_the_bible_check_says_the_same(full, flagged):
    e = {"id": "char-01", "kind": "character", "label": "a courier", "full": full, "speaker": None,
         "first": {"scene": "ch1-s002", "shot": 2}, "appearances": [{"scene": "ch1-s002", "shots": [2]}]}  # fmt: skip
    guarded = bible._guarded([HERO, ILSE], ROWS)
    got = pass2rules.bible_problems([e], guarded, [], [], pass2rules.defaults())
    assert ("name" in [p["code"] for p in got]) is flagged
