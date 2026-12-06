"""The order-0 pin (ADR 0070) against pass 2's own readers: a generated view's {first scene, order 0} names the
speaker from line 1 of the chapter. The view is written literally here: the worker cannot import fleet_review."""

import json
from pathlib import Path

import pytest
from fleet_worker.pass2 import bundle, rules

EARLY = [
    {
        "speaker": "Tamsin",
        "box": "???",
        "forms": ["Tam"],
        "shown_from": {"scene": "ch2-s001", "order": 0},
    }
]
ORDER = ["ch2-s001", "ch2-s002"]


def test_order_zero_names_the_speaker_from_line_one():
    assert rules.box_text(EARLY, ORDER, "ch2-s001", "Tamsin", 0) == "Tamsin"
    assert rules.box_text(EARLY, ORDER, "ch2-s002", "Tamsin", 3) == "Tamsin"
    assert "Tam" in rules.shown_by(EARLY, ORDER, "ch2-s001", 0, strict=False)
    assert (
        rules.shown_by(EARLY, ORDER, "ch2-s001", 0, strict=True) == []
    )  # the orientation: before line 1


def test_a_generated_view_loads_in_the_bundle():
    raw = json.dumps({"chapter": "ch2", "speakers": EARLY}).encode()
    assert bundle._names(raw) == EARLY


# The golden file review/tests/test_pass2rules.py reads too (the packages cannot import each other; final review M2).
GOLDEN = (
    Path(__file__).parents[2] / "review" / "tests" / "golden" / "pass2v2" / "names-view-guard.json"
)
CASES = json.loads(GOLDEN.read_text(encoding="utf-8"))["cases"]


def test_the_golden_file_is_there():
    assert len(CASES) >= 3


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_worker_reader_guards_what_the_golden_file_says(case):
    raw = json.dumps(case["view"]).encode()
    got = rules.guarded_names(case["table_speakers"], bundle._names(raw), bundle._roles(raw))
    assert got == case["guarded"]
