"""A token speaker's id is not a secret (ADR 0085 amendment, 2026-12-08): ch1's protagonist is the names.json row
{speaker: "Protagonist", box: "<HERO_NAME>"}, and its required label is the stand-in "the protagonist". Pass 2 used
to guard the id "Protagonist" too, so a description saying "the protagonist" before the hero's known_from line got
code `name` (ch1-s004, 2026-12-08). The token and its forms (the player's typed name) stay guarded. Invented names."""

import json
from pathlib import Path

import pytest
from fleet_worker.pass2 import config, rules

CFG = config.defaults()
GOLDEN = Path(__file__).parents[2] / "review" / "tests" / "golden" / "pass2v2"
HERO = {"speaker": "Protagonist", "box": "<HERO_NAME>", "forms": ["<HERO_NAME>"], "kind": "name",
        "known_from": {"scene": "ch1-s009", "order": 4}, "shown_from": None}  # fmt: skip
ILSE = {"speaker": "Ilse", "box": "???", "forms": [], "shown_from": None}


def test_a_token_speakers_id_said_in_its_stand_in_is_not_guarded():
    assert rules.guarded_names(["Protagonist", "Ilse"], [HERO, ILSE]) == ["<HERO_NAME>", "Ilse"]


def test_a_default_name_on_a_token_row_stays_guarded():
    # {speaker: <default name>, box: "<HERO_NAME>"}: the default name is not in "the protagonist", so it is a secret
    wren = {**HERO, "speaker": "Wren"}
    assert rules.guarded_names(["Wren"], [wren]) == ["<HERO_NAME>", "Wren"]


@pytest.mark.parametrize(("brief", "flagged"), [
    ("The protagonist steps into the square.", False),
    ("<HERO_NAME> steps into the square.", True),  # the typed name is still the secret
    ("Ilse steps into the square.", True),  # another speaker's id stays guarded
])  # fmt: skip
def test_pass2_lets_the_stand_in_through_before_the_reveal(brief, flagged):
    c = json.loads((GOLDEN / "validate-v2-valid.json").read_text(encoding="utf-8"))
    c["answer"]["entries"][0]["brief"] = brief
    guarded = rules.guarded_names(["Protagonist", "Ilse"], [HERO, ILSE])
    checks = rules.Checks(**{**c["checks"], "guarded": guarded})  # orientation: nobody shown yet
    got = rules.validate_answer(
        c["answer"], c["kind"], c["skeleton"], checks, {**CFG, **c["config"]}
    )
    assert ("name" in [p["code"] for p in got]) is flagged
