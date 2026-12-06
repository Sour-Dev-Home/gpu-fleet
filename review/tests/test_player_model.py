"""player-model.json (ADR 0054): the mod's behaviour as the room plays it, each value with its source."""

import copy

import pytest
from fleet_review.listen import ModelError, check_model, player_model


def test_every_entry_cites_a_source_and_every_switch_has_a_default():
    entries = player_model()["entries"]
    assert len(entries) == 28
    for name, e in entries.items():
        assert e["source"].strip(), name
        assert e["label"].strip(), name
        if not e["decided"]:
            assert e["value"] is not None, name
            if isinstance(e["value"], str):
                assert e["value"] in e["choices"], name


SPEC = {  # (value, decided), as checked with the Metaphor session on 2026-12-03
    "voiced_name_every_box": (False, False),
    "name_once_per_scene": (True, True),
    "unvoiced_reads_speaker_and_line": (True, True),
    "f_reads_description_in_effect": (True, True),
    "f_second_press_repeats": (True, True),
    "nothing_automatic_over_voice": (True, True),
    "f_first_text": ("brief", False),
    "summary_mode": ("queue", False),
    "summary_when": ("before line 1", True),
    "summary_delay_s": (0.5, False),
    "cue_order": ("before the name", False),
    "cue_sound": ("tone", False),
    "cue_tone_hz": (660, False),
    "cue_tone_ms": (120, False),
    "cue_only_on_new_description": (True, True),
    "a_cuts_all_speech": (True, True),
    "next_box_replaces": (True, True),
    "next_line_lead_s": (0.3, True),
    "window_close_stops_reading": (True, False),
    "window_close_stops_descriptions": (False, False),
    "movie_gap_text_auto": (True, False),
    "movie_summary_at_start": (True, True),
    "movie_pause_for_overflow": (False, False),
    "movie_f_reads_gap": (False, False),
    "movie_no_subtitle_cuts": (True, True),
    "description_placement": ("on demand (F)", True),
    "verbosity": ("essential", True),  # ADR 0066, added with the typed entries
    "essential_plays_held": (True, False),
}


def test_description_placement_is_on_demand_with_the_others_kept_and_a_source_that_names_the_unverified_hook():
    e = player_model()["entries"]["description_placement"]
    assert e["choices"] == ["on demand (F)", "before the box", "reading pause", "after the box"]
    assert e["label"] == "Where a box's description plays"
    assert e["source"].startswith("maintainer, 2026-12-04 (#123)") and "presses F" in e["source"]
    assert "#1413" in e["source"] and "unverified" in e["source"]


def test_the_values_are_the_specs():
    entries = player_model()["entries"]
    assert set(entries) == set(SPEC)
    for name, (value, decided) in SPEC.items():
        assert (entries[name]["value"], entries[name]["decided"]) == (value, decided), name


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda e: e.pop("source"), "no source"),
        (lambda e: e.update(source="  "), "no source"),
        (lambda e: e.update(value=None), "needs a value"),
        (lambda e: e.update(colour="red"), "unknown fields"),
        (lambda e: e.update(decided="no"), "decided must be"),
        (lambda e: e.update(choices=["interrupt"]), "choices that include it"),
    ],
    ids=[
        "no source",
        "blank source",
        "no default",
        "unknown field",
        "decided not bool",
        "bad choices",
    ],
)
def test_check_model_refuses_an_entry_without_what_the_page_needs(change, message):
    doc = copy.deepcopy(player_model())
    change(doc["entries"]["summary_mode"])
    with pytest.raises(ModelError, match=message):
        check_model(doc)


def test_choices_are_for_text_values_only():
    doc = copy.deepcopy(player_model())
    doc["entries"]["cue_tone_hz"]["choices"] = [660]
    with pytest.raises(ModelError, match="text values only"):
        check_model(doc)


def test_typed_entries_add_the_verbosity_and_held_essential_switches():
    entries = player_model()["entries"]
    v = entries["verbosity"]
    assert (v["value"], v["decided"], v["choices"]) == (
        "essential",
        True,
        ["off", "essential", "every", "full"],
    )
    h = entries["essential_plays_held"]
    assert (h["value"], h["decided"]) == (True, False)
    assert (
        entries["summary_when"]["value"] == "before line 1"
        and entries["summary_delay_s"]["value"] == 0.5
    )
