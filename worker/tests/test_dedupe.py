"""The shared list helpers: dropping repeated items, and spotting a model's repetition loop (ADR 0135)."""

from fleet_worker.dedupe import dedupe, repeats


def test_dedupe_keeps_the_first_of_each_item_compared_by_strip_and_casefold():
    assert dedupe(["Waits.", " waits. ", "Walks", "WAITS."]) == ["Waits.", "Walks"]


def test_dedupe_compares_people_objects_by_their_normalised_values():
    a = {"appearance": "Tall woman", "position": "left", "doing": "waits"}
    b = {"appearance": " tall woman ", "position": "LEFT", "doing": "waits"}
    c = {**a, "doing": "walks"}
    assert dedupe([a, b, c]) == [a, c]


def test_repeats_is_true_when_one_item_appears_more_than_twice():
    assert repeats(["a", "b", "A ", " a"])
    assert not repeats(["a", "b", "A "])
    assert not repeats([])
