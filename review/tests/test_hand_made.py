"""A hand-made pass2.json (ADR 0100) loads, is reviewed and exports like a model answer. Invented text only."""

import hashlib
import json

import pytest
from fleet_review import export, listen, pass2review, pass2rules
from fleet_review.sources import load_scenes

CHECKS = {"guarded": [], "shown": {}, "script": [], "literals": [], "marks": [], "exact": []}
ENTRIES = [
    {"id": "orientation", "seq": 1, "type": "orientation", "importance": "essential", "shots": [1],
     "brief": "Morning.", "full": "Morning in a square."},
    {"id": "box:demo_002:3", "seq": 2, "type": "box", "event": "demo_002", "order": 3, "shots": [2],
     "importance": "detail", "brief": "A satchel.", "full": "A satchel on the cobbles."},
]  # fmt: skip
HAND = {
    "schema": "pass2-v2", "scene": "ch1-s002", "kind": "evt", "producer": "hand", "key": None, "model": None,
    "model_digest": None, "prompt_version": None, "based_on": "0" * 64, "started_from": "blank", "flags": [],
    "checks": CHECKS, "entries": ENTRIES,
}  # fmt: skip
IMPORTANCE = "The importance of this scene's lines is not confirmed yet."
TEXTS_WAIT = "The pass 2 texts are waiting for you."


@pytest.fixture
def hand(data):
    d = data / "ch1-s002"
    d.mkdir(exist_ok=True)
    (d / "pass2.json").write_text(json.dumps(HAND), encoding="utf-8")
    return d


def test_a_hand_made_pass2_loads_as_pass2_output(hand):
    doc, sha = listen.load_machine(hand)
    assert doc["producer"] == "hand" and doc["based_on"] == "0" * 64 and len(sha) == 64


def test_a_draft_may_carry_its_origin_and_its_checks(tmp_path):
    p = tmp_path / "pass2-draft.json"
    draft = {"schema": "pass2-v2", "scene": "ch1-s002", "kind": "evt", "producer": "hand",
             "started_from": "model", "checks": CHECKS, "snap_t": 1.0, "flags": [], "entries": ENTRIES}  # fmt: skip
    p.write_text(json.dumps(draft), encoding="utf-8")
    assert listen.load_doc(p, machine=False)["started_from"] == "model"


def test_the_pass2_page_says_made_by_hand_never_model_none(hand, client):
    html = client.get("/scene/ch1-s002/pass2").text
    assert "Made by hand in the scene editor." in html and "Model None" not in html


def test_a_hand_made_file_asks_for_its_texts_but_not_for_importance(hand, data, store):
    reasons = {i.reason for i in pass2review.queue_items(data, load_scenes(data), store)}
    assert TEXTS_WAIT in reasons and IMPORTANCE not in reasons


def test_a_reviewed_hand_made_file_exports_its_scene_card(hand, data, store):
    sha = hashlib.sha256((hand / "pass2.json").read_bytes()).hexdigest()
    texts = {"entries": [
        {"id": e["id"], "brief": e["brief"], "full": e["full"]}
        | ({"importance": e["importance"]} if e["type"] in pass2rules.PROPOSES else {})
        for e in ENTRIES
    ]}  # fmt: skip
    store.add("ch1-s002", pass2review.TEXTS, "confirm", texts, based_on=sha)
    card = export._scene_card_for(data, "ch1-s002", store)
    assert isinstance(card, dict), card


def test_answer_flags_mirror_the_workers():
    entries = [
        {"id": "silent:1", "type": "silent", "room": 1.0, "importance": "essential", "brief": "x" * 30},
        {"id": "silent:2", "type": "silent", "room": 1.0, "importance": "detail", "brief": "y" * 30},
        {"id": "silent:3", "type": "silent", "room": 9.0, "importance": "detail", "brief": "short"},
        {"id": "card", "type": "card", "brief": "z" * 300},
    ]  # fmt: skip
    assert pass2rules.answer_flags(entries, 15.0, 0.5) == [
        {"flag": "pause-needed",
         "reasons": ["silent:1: the brief needs 2.0 s; the room is 1.0 s less a 0.5 s margin"]},
        {"flag": "gap-overflow",
         "reasons": ["silent:2: the brief needs 2.0 s; the room is 1.0 s less a 0.5 s margin"]},
    ]  # fmt: skip


def test_is_hand():
    assert pass2rules.is_hand(HAND) and not pass2rules.is_hand({**HAND, "producer": "fleet-pass2"})
    assert not pass2rules.is_hand(None) and not pass2rules.is_hand([])
