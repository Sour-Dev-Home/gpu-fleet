"""The order-0 pin (ADR 0070) against pass 2's own readers: a generated view's {first scene, order 0} names the
speaker from line 1 of the chapter. The view is written literally here: the worker cannot import fleet_review."""

import json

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


# The same view and expected sets as review/tests/test_pass2rules.py (the packages cannot import each other).
AGREED_VIEW = {
    "chapter": "d1",
    "speakers": [
        {"speaker": "Ilse", "box": "???", "forms": [], "shown_from": None},
        {
            "speaker": "Ferryman",
            "box": "Ferryman",
            "forms": [],
            "shown_from": {"scene": "d1-s001", "order": 0},
        },
    ],
    "roles": ["Ferryman"],
}
AGREED_TABLE = ["Ilse", "Ferryman"]


def test_the_worker_reader_guards_what_the_review_reader_guards():
    raw = json.dumps(AGREED_VIEW).encode()
    got = rules.guarded_names(AGREED_TABLE, bundle._names(raw), bundle._roles(raw))
    assert got == ["Ilse"]
    bare = json.dumps({k: v for k, v in AGREED_VIEW.items() if k != "roles"}).encode()
    got = rules.guarded_names(AGREED_TABLE, bundle._names(bare), bundle._roles(bare))
    assert got == ["Ferryman", "Ilse"]  # a file without roles guards as today
