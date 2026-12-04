import json

import pytest
from fleet_review import pass2review as pr


def pairs(both_ess, model_only, conf_only, both_det):
    return (
        [("essential", "essential")] * both_ess
        + [("essential", "detail")] * model_only
        + [("detail", "essential")] * conf_only
        + [("detail", "detail")] * both_det
    )


def test_agreement_on_a_fixed_set():
    a = pr.agreement(pairs(18, 2, 0, 40))  # (model, confirmed)
    assert (
        a.n == 60 and a.recall == 1.0 and a.kappa == pytest.approx(0.9231, abs=1e-4) and a.trusted
    )


def test_one_missed_essential_in_eighteen_fails_the_recall_bar():
    a = pr.agreement(pairs(17, 2, 1, 40))
    assert a.recall == pytest.approx(17 / 18) and not a.trusted


def test_fifty_nine_entries_are_never_trusted():
    assert not pr.agreement(pairs(18, 0, 0, 41)).trusted


def test_everything_essential_fails_on_kappa():
    a = pr.agreement(pairs(18, 42, 0, 0))
    assert a.recall == 1.0 and a.kappa == pytest.approx(0.0) and not a.trusted


def test_no_confirmed_essential_gives_no_recall_and_no_trust():
    a = pr.agreement(pairs(0, 0, 0, 60))
    assert a.recall is None and a.kappa is None and not a.trusted


DOC = {
    "schema": "pass2-v2",
    "scene": "ch1-s002",
    "kind": "evt",
    "key": "k",
    "model": "m:1",
    "model_digest": "d",
    "prompt_version": "pass2-v2",
    "names_sha256": "n",
    "bible_sha256": "b",
    "flags": [{"flag": "silent-unsure", "reasons": ["silent:1 ..."]}],
    "checks": {"guarded": [], "shown": {}, "script": [], "literals": [], "marks": []},
    "entries": [
        {
            "id": "orientation",
            "seq": 1,
            "type": "orientation",
            "importance": "essential",
            "shots": [1],
            "brief": "Morning.",
            "full": "Morning in a square.",
        },
        {
            "id": "box:demo_002:3",
            "seq": 2,
            "type": "box",
            "event": "demo_002",
            "order": 3,
            "shots": [2],
            "importance": "detail",
            "brief": "A satchel.",
            "full": "A satchel on the cobbles.",
        },
    ],
}


@pytest.fixture
def scene(data):
    d = data / "ch1-s002"
    d.mkdir(exist_ok=True)
    (d / "pass2.json").write_text(json.dumps(DOC), encoding="utf-8")
    (data / "review").mkdir(exist_ok=True)
    (data / "review" / pr.REFERENCE).write_text('{"scenes": ["ch1-s002"]}', encoding="utf-8")
    return d


def test_queue_reasons_for_an_unreviewed_reference_scene(scene, data, store):
    from fleet_review.sources import load_scenes

    reasons = {i.reason for i in pr.queue_items(data, load_scenes(data), store)}
    assert {"importance unconfirmed", "pass 2 not reviewed", "pass 2 silent-unsure"} <= reasons


def test_confirming_importance_records_both_values_and_clears_the_reason(
    scene, data, store, client
):
    r = client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "importance", "entries": {"box:demo_002:3": "essential"}},
    )
    assert r.status_code == 200
    c = store.effective("ch1-s002", pr.IMPORTANCE_T)
    assert c.kind == "set" and c.value == {
        "model": "m:1",
        "prompt_version": "pass2-v2",
        "entries": {"box:demo_002:3": {"model": "detail", "confirmed": "essential"}},
    }
    from fleet_review.sources import load_scenes

    assert "importance unconfirmed" not in {
        i.reason for i in pr.queue_items(data, load_scenes(data), store)
    }


def test_importance_must_cover_every_box_and_silent_entry_and_nothing_else(scene, client):
    r = client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "importance", "entries": {"orientation": "essential"}},
    )
    assert r.status_code == 400


def test_a_confirmation_on_an_old_pass2_is_not_shown(scene, data, store, client):
    client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "importance", "entries": {"box:demo_002:3": "detail"}},
    )
    (scene / "pass2.json").write_text(
        json.dumps({**DOC, "key": "k2"}), encoding="utf-8"
    )  # pass 2 ran again
    from fleet_review.sources import load_scenes

    reasons = {i.reason for i in pr.queue_items(data, load_scenes(data), store)}
    assert (
        "importance unconfirmed" in reasons
        and "stale: pass 2 ran again since your review" in reasons
    )


def test_edited_texts_are_checked_with_pass2s_own_checks(scene, client):
    entries = [
        {
            "id": "orientation",
            "brief": "Morning at box:demo_002:3.",
            "full": "Morning in a square.",
        },
        {
            "id": "box:demo_002:3",
            "brief": "A satchel.",
            "full": "A satchel on the cobbles.",
            "importance": "detail",
        },
    ]
    r = client.post("/api/scene/ch1-s002/pass2v2", json={"action": "texts", "entries": entries})
    assert r.status_code == 400 and "scaffolding" in r.text


def test_the_page_lists_entries_by_seq_with_type_caps_and_toggles(scene, client):
    page = client.get("/scene/ch1-s002/pass2").text
    assert page.index("orientation") < page.index("box:demo_002:3")
    assert "name='imp-box:demo_002:3'" in page and "name='imp-orientation'" not in page
    assert "120" in page  # the box brief cap is shown


@pytest.mark.parametrize(
    "body",
    [
        {"action": "importance", "entries": "x"},
        {"action": "importance", "entries": ["a"]},
        {"action": "importance", "entries": {"box:demo_002:3": ["essential"]}},
        {"action": "verdicts", "entries": "x"},
        {"action": "verdicts", "entries": {"orientation": ["correct"]}},
        {"action": "texts", "entries": "x"},
        {"action": "texts", "entries": [1, 2]},
        {"action": "texts"},
        {"action": ["texts"]},
    ],
)
def test_malformed_bodies_are_400_never_500(scene, client, body):
    assert client.post("/api/scene/ch1-s002/pass2v2", json=body).status_code == 400


def test_verdicts_merge_and_the_queue_page_shows_the_agreement_table(scene, store, client):
    r = client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "verdicts", "entries": {"orientation": "correct"}},
    )
    assert r.status_code == 200
    client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "verdicts", "entries": {"box:demo_002:3": "wrong"}},
    )
    assert store.effective("ch1-s002", pr.VERDICT_T).value["entries"] == {
        "orientation": "correct",
        "box:demo_002:3": "wrong",
    }
    client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "importance", "entries": {"box:demo_002:3": "essential"}},
    )
    home = client.get("/").text
    assert "Importance agreement" in home and "m:1" in home
