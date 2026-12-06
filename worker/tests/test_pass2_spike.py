import random

import pytest
from fleet_worker.pass2 import config, spike

GOOD = {
    "accuracy": "correct",
    "repeats": "no",
    "resolves": "yes",
    "importance": "yes",
    "listen": 3,
    "person": "yes",
}
BAD = {
    "accuracy": "wrong",
    "repeats": "yes",
    "resolves": "no",
    "importance": "no",
    "listen": 1,
    "person": "no",
}


def test_seal_gives_each_scene_both_models_in_a_random_order():
    key = spike.seal(["s2", "s1", "s3"], ("small", "large"), random.Random(0))
    assert sorted(key) == ["s1", "s2", "s3"]
    assert all(sorted(v.values()) == ["large", "small"] for v in key.values())
    assert (
        len({v["A"] for v in key.values()}) == 2
    )  # with seed 0 both orders occur (pins the shuffle is used)


def test_entry_score_counts_the_rubric():
    assert spike.entry_score(GOOD) == 2 + 1 + 1 + 1 + 2 + 1
    assert spike.entry_score(BAD) == 0
    assert spike.entry_score({**GOOD, "resolves": "n.a.", "person": "n.a."}) == 6


@pytest.mark.parametrize(
    "bad",
    [
        {**GOOD, "listen": 4},
        {**GOOD, "listen": True},
        {**GOOD, "accuracy": "ok"},
        {k: v for k, v in GOOD.items() if k != "person"},
    ],
)
def test_a_malformed_rubric_is_refused(bad):
    with pytest.raises(spike.RubricError):
        spike.entry_score(bad)


def test_tally_unblinds_with_the_key():
    key = {"s1": {"A": "large", "B": "small"}}
    totals = spike.tally(key, {"s1": {"orientation": {"A": GOOD, "B": BAD}}})
    assert totals["large"] == spike.Totals("large", 1, 0, 8)
    assert totals["small"] == spike.Totals("small", 1, 1, 0)


def test_tally_refuses_a_one_sided_entry_and_an_unknown_scene():
    with pytest.raises(spike.RubricError, match="score both A and B"):
        spike.tally({"s1": {"A": "a", "B": "b"}}, {"s1": {"orientation": {"A": GOOD}}})
    with pytest.raises(spike.RubricError, match="not in the spike key"):
        spike.tally({}, {"s9": {}})


def test_tally_names_scene_entry_and_side_of_a_malformed_rubric():
    key = {"s1": {"A": "a", "B": "b"}}
    partial = {k: v for k, v in GOOD.items() if k != "accuracy"}  # an unscored radio group
    with pytest.raises(spike.RubricError, match=r"s1 orientation B: "):
        spike.tally(key, {"s1": {"orientation": {"A": GOOD, "B": partial}}})


def test_tally_reports_every_entry_left_unscored_on_a_side():
    key = {"s1": {"A": "a", "B": "b"}, "s2": {"A": "b", "B": "a"}}
    scores = {"s1": {"orientation": {"A": GOOD, "B": GOOD}}}
    expected = {"s1": ["orientation", "box:e1:3"], "s2": ["orientation"]}
    with pytest.raises(spike.RubricError) as e:
        spike.tally(key, scores, expected)
    text = str(e.value)
    assert "unscored" in text
    for gap in ("s1 box:e1:3 A", "s1 box:e1:3 B", "s2 orientation A", "s2 orientation B"):
        assert gap in text
    assert "s1 orientation" not in text
    assert spike.tally(key, scores, {"s1": ["orientation"]})["a"].entries == 1


@pytest.mark.parametrize(
    "inc, ch, winner",
    [
        (
            spike.Totals("8b", 60, 3, 100),
            spike.Totals("30b", 60, 2, 50),
            "30b",
        ),  # fewer wrong wins, whatever the score
        (spike.Totals("8b", 60, 2, 100), spike.Totals("30b", 60, 3, 999), "8b"),
        (
            spike.Totals("8b", 60, 2, 100),
            spike.Totals("30b", 60, 2, 115),
            "30b",
        ),  # exactly +15% is enough
        (
            spike.Totals("8b", 60, 2, 100),
            spike.Totals("30b", 60, 2, 114),
            "8b",
        ),  # just under is not
        (
            spike.Totals("8b", 60, 0, 0),
            spike.Totals("30b", 60, 0, 0),
            "8b",
        ),  # both zero: 0 >= 1.15 * 0 holds, but a zero score earns nothing, so the 8B stays
        (
            spike.Totals("8b", 60, 2, 0),
            spike.Totals("30b", 60, 2, 1),
            "30b",
        ),  # any positive score beats a zero one at equal wrong
    ],
)
def test_decide_applies_the_spec_rule(inc, ch, winner):
    assert spike.decide({inc.model: inc, ch.model: ch}, incumbent="8b").winner == winner


def test_decide_refuses_unequal_entry_counts():
    with pytest.raises(ValueError, match="same entries"):
        spike.decide(
            {"8b": spike.Totals("8b", 60, 0, 1), "30b": spike.Totals("30b", 59, 0, 1)},
            incumbent="8b",
        )


def test_code_metrics_count_missing_ids_caps_and_fit():
    cfg = config.defaults()
    bundle = {
        "entries": [
            {"id": "orientation", "type": "orientation", "shots": [], "refer_as": {}},
            {"id": "silent:1", "type": "silent", "shots": [3], "room": 3.0, "refer_as": {}},
        ]
    }
    answer = {
        "entries": [
            {"id": "silent:1", "brief": "x" * 101, "full": "x" * 101, "importance": "detail"}
        ]
    }
    got = spike.code_metrics(bundle, answer, cfg, cps=15.0)
    assert got == {"missing": 1, "extra": 0, "cap_hits": 1, "no_fit": 1}


def test_the_sheet_hides_the_models_and_escapes_text():
    bundles = {
        "s1": {
            "entries": [{"id": "box:e1:3", "type": "box", "shots": [1], "refer_as": {}}],
            "dialogue": [],
        }
    }
    answers = {
        "s1": {
            "A": {
                "entries": [
                    {"id": "box:e1:3", "brief": "<b>x</b>", "full": "y", "importance": "detail"}
                ]
            },
            "B": {
                "entries": [
                    {"id": "box:e1:3", "brief": "z", "full": "w", "importance": "essential"}
                ]
            },
        }
    }
    html = spike.render_sheet(bundles, answers, clips={"s1": {1: "../../s1/shots/abc.mp4"}})
    assert "box:e1:3" in html and "&lt;b&gt;x&lt;/b&gt;" in html and "<b>x</b>" not in html
    assert "qwen" not in html.lower() and "gemma" not in html.lower()
    assert "../../s1/shots/abc.mp4" in html
