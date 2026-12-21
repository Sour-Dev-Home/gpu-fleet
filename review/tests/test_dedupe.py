from fleet_review.dedupe import dedupe


def test_dedupe_keeps_the_first_of_each_string_compared_by_strip_and_casefold():
    assert dedupe(["Waits.", " waits. ", "Walks", "WAITS."]) == ["Waits.", "Walks"]
