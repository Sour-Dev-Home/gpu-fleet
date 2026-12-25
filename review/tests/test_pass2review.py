import hashlib
import json
import random

import pytest
from fleet_review import export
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


IMPORTANCE = "The importance of this scene's lines is not confirmed yet."
TEXTS_WAIT = "The pass 2 texts are waiting for you."


def test_queue_reasons_for_an_unreviewed_reference_scene(scene, data, store):
    from fleet_review.sources import load_scenes

    items = pr.queue_items(data, load_scenes(data), store)
    assert {(i.stage, i.kind) for i in items} == {(5, "pass2")}  # Check cards (ADR 0092)
    reasons = {i.reason for i in items}
    assert {IMPORTANCE, TEXTS_WAIT, "Pass 2 flagged this scene: silent-unsure."} <= reasons


def test_an_entry_without_a_type_does_not_break_the_queue(scene, data, store):
    from fleet_review.sources import load_scenes

    odd = {**DOC, "entries": [{"id": "x"}]}
    (scene / "pass2.json").write_text(json.dumps(odd), encoding="utf-8")
    assert TEXTS_WAIT in {i.reason for i in pr.queue_items(data, load_scenes(data), store)}


def test_the_queue_asks_for_no_importance_where_no_text_takes_one(scene, data, store):
    from fleet_review.sources import load_scenes

    only = {**DOC, "entries": DOC["entries"][:1]}
    (scene / "pass2.json").write_text(json.dumps(only), encoding="utf-8")
    reasons = {i.reason for i in pr.queue_items(data, load_scenes(data), store)}
    assert IMPORTANCE not in reasons and TEXTS_WAIT in reasons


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

    reasons = {i.reason for i in pr.queue_items(data, load_scenes(data), store)}
    assert IMPORTANCE not in reasons and TEXTS_WAIT in reasons


def test_importance_must_cover_every_box_and_silent_entry_and_nothing_else(scene, client):
    r = client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "importance", "entries": {"orientation": "essential"}},
    )
    assert r.status_code == 400


CHANGED = "This scene changed after your review. Save it again to keep its card."


@pytest.mark.parametrize("name", ["ch1-s001", "ch1-s002"])  # a movie scene and an in-engine one
@pytest.mark.parametrize("hand", [False, True])
def test_the_queue_tells_a_changed_scene_from_one_never_reviewed(data, store, name, hand):
    from fleet_review.sources import load_scenes

    (data / name).mkdir(exist_ok=True)
    doc = {**DOC, "producer": "hand"} if hand else DOC
    (data / name / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")

    def cards(stale=None):
        items = pr.queue_items(data, load_scenes(data), store, stale)
        return {i.scene: i for i in pr.scene_cards(items)}

    never = cards()[name]
    assert CHANGED not in never.reason and TEXTS_WAIT in never.reason
    store.add(name, pr.TEXTS, "confirm", {"entries": []}, based_on="0" * 64)
    changed = cards()[name]
    assert CHANGED in changed.reason and TEXTS_WAIT not in changed.reason
    assert "Pass 2 ran again" not in changed.reason
    assert changed.url == f"/scene/{name}/pass2"
    if hand:  # ADR 0102: the inputs changed too, so the card opens the editor
        assert cards(lambda s, d: True)[name].url == f"/scene/{name}/edit"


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
    assert IMPORTANCE in reasons and CHANGED in reasons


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


def test_the_checks_pass2_stored_carry_its_exact_case_names(scene, client):
    # ADR 0086: pass2.json keeps `exact` (only when not empty); the rebuilt checks honour it
    doc = {**DOC, "checks": {**DOC["checks"], "guarded": ["More"], "exact": ["More"]}}
    (scene / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")

    def post(brief):
        entries = [
            {"id": "orientation", "brief": brief, "full": "Morning in a square."},
            {"id": "box:demo_002:3", "brief": "A satchel.", "full": "A satchel on the cobbles.",
             "importance": "detail"},
        ]  # fmt: skip
        return client.post(
            "/api/scene/ch1-s002/pass2v2", json={"action": "texts", "entries": entries}
        )

    ok = post("More rain.")
    assert ok.status_code == 400  # a sentence start still counts as the name (fail closed)
    ok = post("Then more rain.")
    assert ok.status_code == 200, ok.text
    r = post("More waits.")
    assert r.status_code == 400 and "names More, who" in r.text


def page(client):
    r = client.get("/scene/ch1-s002/pass2")
    assert r.status_code == 200, r.text
    return r.text


def test_the_page_has_one_primary_save_review_and_none_of_the_three_old_saves(scene, client):
    html = page(client)
    assert html.count("class='btn p'") == 1
    assert (
        "<button id=save-review class='btn p' aria-describedby=save-why disabled>Save</button>"
        in html
    )
    assert "<span class=why id=save-why>Nothing to save yet</span>" in html
    for old in (
        "save-texts",
        "save-importance",
        "save-verdicts",
        "type=radio",
        "maxlength",
        "class=badge",
    ):
        assert old not in html, old
    assert (
        "class='pill todo'>not reviewed<" in html
        and "1 needs an importance, 2 need a verdict." in html
    )


def test_nothing_is_pressed_on_load_and_the_model_s_importance_is_a_fact(scene, client):
    html = page(client)
    assert "aria-pressed=true" not in html and "data-saved" not in html
    assert "<span class=dim>Suggested: detail</span>" in html
    assert "data-decision=importance" in html and html.count("data-decision=verdict") == 2


def test_saved_answers_are_pressed_with_data_saved(scene, client):
    texts = [REVIEW_TEXTS[0], {**REVIEW_TEXTS[1], "importance": "detail"}]
    r = review(
        client,
        texts=texts,
        importance={"box:demo_002:3": "detail"},
        verdicts={"orientation": "correct"},
    )
    assert r.status_code == 200, r.text
    html = page(client)
    assert "data-v=detail aria-pressed=true data-saved" in html
    assert "data-v=correct aria-pressed=true data-saved" in html
    assert "class='pill todo'>in progress<" in html and "1 needs a verdict." in html
    assert "<span class=why id=save-why>Saved; nothing new</span>" in html


def test_an_answered_unreviewed_draft_can_be_saved(scene, client):
    client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "importance", "entries": {"box:demo_002:3": "detail"}},
    )
    html = page(client)
    assert "<button id=save-review class='btn p' aria-describedby=save-why>Save</button>" in html
    assert "<span class=why id=save-why hidden></span>" in html


def test_answers_on_an_older_pass2_are_not_pressed(scene, client):
    review(client, importance={"box:demo_002:3": "essential"}, verdicts={"orientation": "correct"})
    (scene / "pass2.json").write_text(
        json.dumps({**DOC, "key": "k2"}), encoding="utf-8"
    )  # pass 2 ran again
    html = page(client)
    assert "aria-pressed=true" not in html and "class='pill todo'>not reviewed<" in html


def test_fields_are_labelled_and_places_are_words(scene, client):
    html = page(client)
    assert (
        "<label for=p2-brief-1>Brief</label>" in html
        and "<textarea id=p2-brief-1 class=brief" in html
    )
    assert "<label for=p2-full-2>Full</label>" in html
    assert (
        "<h2 id=p2-h-1>Before the first line</h2>" in html
        and "<h2 id=p2-h-2>At line 1</h2>" in html
    )
    assert html.index("id=p2-t-1 ") < html.index("id=p2-t-2 ")  # by seq
    assert html.count("data-sampled=1") == 2  # a reference scene is sampled whole
    assert "At a line · 2 of 2" in html


def test_flags_are_notes_and_the_draft_is_in_about(scene, client):
    doc = {
        **DOC,
        "flags": [{"flag": "join-low", "reasons": ["line demo_002:3 scores 0.40, under 0.6"]}],
    }
    (scene / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")
    html = page(client)
    t2 = html[html.index("id=p2-t-2 ") :]
    assert (
        "<p class=note><b>Check.</b>Pass 2 was not sure which frames go with this line.</p>" in t2
    )
    assert "<summary>About this draft</summary>" in html and "Model m:1, prompt pass2-v2." in html
    assert "Flags:" not in html


def test_an_over_cap_flag_says_in_plain_words_what_to_do(scene, client):
    # ADR 0096: pass 2 writes a scene with an over-long text and flags it; the page says to shorten it
    doc = {
        **DOC,
        "flags": [
            {"flag": "over-cap", "reasons": ["orientation brief is 165 characters; the cap is 160"]}
        ],
    }
    (scene / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")
    html = page(client)
    assert "<p>A text is longer than its cap: shorten it before export.</p>" in html
    assert "Pass 2 flagged over-cap" not in html


def test_a_fragment_flag_says_in_plain_words_what_to_do(scene, client):
    # ADR 0114: a movie cue still not a sentence after pass 2's one repair is flagged; the page says to rewrite it
    doc = {
        **DOC,
        "flags": [{"flag": "fragment", "reasons": ["silent:1 brief must be one full sentence"]}],
    }
    (scene / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")
    html = page(client)
    assert "<p>A cue is not a full sentence: rewrite it before export.</p>" in html
    assert "Pass 2 flagged fragment" not in html


def test_labels_and_ids_are_escaped(scene, client):
    doc = json.loads(json.dumps(DOC))
    doc["entries"][1]["label"] = "<b>x</b>'"
    (scene / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")
    html = page(client)
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html


def test_a_draft_without_texts_still_renders(scene, client):
    (scene / "pass2.json").write_text(
        json.dumps({**DOC, "entries": [], "flags": []}), encoding="utf-8"
    )
    html = page(client)
    assert "No texts in this draft." in html and "class=p2-text" not in html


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
    home = client.get("/?view=all").text
    assert "Model agreement" in home and "m:1" in home  # under the list view since ADR 0092


# --- the bar exactly, the grouping, trust in the queue, and unreadable files ---


def test_recall_exactly_at_the_bar_is_trusted_and_one_notch_below_is_not():
    # 19 of 20 confirmed essentials marked essential = 0.95; n = 19 + 0 + 1 + 40 = 60
    at = pr.agreement(pairs(19, 0, 1, 40))
    assert at.n == 60 and at.recall == 0.95 and at.trusted
    # 18 of 19 = 0.947; n = 18 + 0 + 1 + 41 = 60
    below = pr.agreement(pairs(18, 0, 1, 41))
    assert below.n == 60 and below.recall < 0.95 and not below.trusted


def test_kappa_exactly_at_the_bar_is_trusted_and_one_notch_below_is_not():
    # a=30 b=12 c=0 d=18: 2ad / ((a+b)(b+d) + a*d) = 1080 / 1800 = 0.6 exactly
    at = pr.agreement(pairs(30, 12, 0, 18))
    assert at.n == 60 and at.recall == 1.0 and at.kappa == 0.6 and at.trusted
    # a=30 b=13 c=0 d=17: 1020 / (43 * 30 + 510) < 0.6
    below = pr.agreement(pairs(30, 13, 0, 17))
    assert below.kappa < 0.6 and not below.trusted


def row(model, prompt, entries):
    return {
        "model": model,
        "prompt_version": prompt,
        "entries": {i: {"model": m, "confirmed": c} for i, (m, c) in entries.items()},
    }


def put(store, scene, value):
    return store.add(scene, pr.IMPORTANCE_T, "set", value, based_on="x")


def test_agreement_groups_by_model_and_prompt_and_keeps_only_live_latest_rows(store):
    put(store, "ch1-s001", row("m:1", "p1", {"x1": ("essential", "essential")}))
    put(  # a later confirmation on the same scene supersedes the earlier one
        store,
        "ch1-s001",
        row("m:1", "p1", {"x1": ("detail", "essential"), "x2": ("detail", "detail")}),
    )
    put(store, "ch1-s002", row("m:1", "p1", {"y1": ("essential", "essential")}))
    put(store, "ch1-s002", row("m:2", "p1", {"y1": ("detail", "detail")}))
    put(store, "ch1-s002", row("m:1", "p2", {"y1": ("essential", "detail")}))
    undone = put(store, "ch1-s002", row("m:1", "p2", {"y1": ("essential", "essential")}))
    store.revert(undone.id)  # the revert leaves the earlier live row counting
    put(store, "ch1-s003", row("m:1", "p1", {"z1": ("essential", "essential")}))  # not a reference
    got = pr.agreement_by_model(store, {"ch1-s001", "ch1-s002"})
    assert {k: v.n for k, v in got.items()} == {
        ("m:1", "p1"): 3,
        ("m:2", "p1"): 1,
        ("m:1", "p2"): 1,
    }
    assert got[("m:1", "p1")].recall == 0.5


def test_agreement_skips_malformed_rows_instead_of_raising(store):
    put(store, "ch1-s001", row("m:1", "p1", {"x1": ("essential", "essential")}))
    for bad in (
        "garbage",
        {"model": "m:1", "prompt_version": "p1"},
        {"model": "m:1", "prompt_version": "p1", "entries": "x"},
        {"model": "m:1", "prompt_version": "p1", "entries": {"x": "notadict"}},
        {"model": "m:1", "prompt_version": "p1", "entries": {"x": {"model": "detail"}}},
    ):
        put(store, "ch1-s001", bad)
    got = pr.agreement_by_model(store, {"ch1-s001"})
    assert {k: v.n for k, v in got.items()} == {("m:1", "p1"): 1}


def seed_trust(store, n_pairs):
    ents = {f"e{i}": ("essential", "essential") for i in range(18)}
    ents |= {f"d{i}": ("detail", "detail") for i in range(n_pairs - 18)}
    put(store, "ch1-s001", row("m:1", "pass2-v2", ents))


def reasons_of(scene_dir, data, store, which):
    from fleet_review.sources import load_scenes

    return {i.reason for i in pr.queue_items(data, load_scenes(data), store) if i.scene == which}


def test_a_trusted_model_needs_no_importance_confirmation_outside_the_reference_scenes(
    scene, data, store
):
    (data / "review" / pr.REFERENCE).write_text('{"scenes": ["ch1-s001"]}', encoding="utf-8")
    seed_trust(store, 60)
    assert IMPORTANCE not in reasons_of(scene, data, store, "ch1-s002")
    (data / "review" / pr.REFERENCE).write_text(
        '{"scenes": ["ch1-s001", "ch1-s002"]}', encoding="utf-8"
    )  # a reference scene is always confirmed by hand
    assert IMPORTANCE in reasons_of(scene, data, store, "ch1-s002")


def test_an_untrusted_model_still_needs_importance_confirmation(scene, data, store):
    (data / "review" / pr.REFERENCE).write_text('{"scenes": ["ch1-s001"]}', encoding="utf-8")
    seed_trust(store, 59)
    assert IMPORTANCE in reasons_of(scene, data, store, "ch1-s002")


def test_a_corrupt_pass2_json_is_a_queue_reason_not_a_500(scene, data, store, client):
    (scene / "pass2.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(pr.Unreadable):
        pr.load_v2(scene)
    from fleet_review.sources import load_scenes

    (item,) = [i for i in pr.queue_items(data, load_scenes(data), store) if i.scene == "ch1-s002"]
    assert (item.stage, item.kind) == (0, "problem")  # a note above the deck (ADR 0092)
    assert item.reason == "Can't read: pass2.json unreadable"
    assert client.get("/").status_code == 200
    assert client.get("/scene/ch1-s002/pass2").status_code == 422
    r = client.post("/api/scene/ch1-s002/pass2v2", json={"action": "importance", "entries": {}})
    assert r.status_code == 422


def test_a_corrupt_reference_list_is_a_queue_reason_not_a_500(scene, data, store, client):
    (data / "review" / pr.REFERENCE).write_text("{not json", encoding="utf-8")
    with pytest.raises(pr.Unreadable):
        pr.reference_scenes(data)
    from fleet_review.sources import load_scenes

    got = {(i.stage, i.reason) for i in pr.queue_items(data, load_scenes(data), store)}
    assert (0, f"Can't read: {pr.REFERENCE} unreadable") in got
    assert client.get("/").status_code == 200


def _no_importance_doc():
    doc = json.loads(json.dumps(DOC))
    del doc["entries"][1]["importance"]
    return doc


def test_importance_value_keeps_a_missing_model_importance_as_none():
    got = pr.importance_value(_no_importance_doc(), {"box:demo_002:3": "detail"})
    assert got["entries"] == {"box:demo_002:3": {"model": None, "confirmed": "detail"}}


def test_a_scene_without_a_model_importance_saves_and_exports(data, store, client):
    from fleet_review import cli

    d = data / "ch1-s002"
    d.mkdir(exist_ok=True)
    (d / "pass2.json").write_text(json.dumps(_no_importance_doc()), encoding="utf-8")
    texts = [
        {"id": "orientation", "brief": "Morning.", "full": "Morning in a square."},
        {"id": "box:demo_002:3", "brief": "A satchel.", "full": "A satchel on the cobbles.",
         "importance": "essential"},
    ]  # fmt: skip
    r = client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "review", "texts": texts, "importance": {"box:demo_002:3": "essential"}},
    )
    assert r.status_code == 200, r.text
    assert cli.main(["export", "--data", str(data)]) == 0
    card = json.loads((d / "scene-card.json").read_text(encoding="utf-8"))
    assert card["entries"][1]["importance"] == "essential"


def test_agreement_ignores_entries_the_model_gave_no_importance(store):
    put(
        store, "ch1-s001", row("m:1", "p1", {"x1": (None, "essential"), "x2": ("detail", "detail")})
    )
    got = pr.agreement_by_model(store, {"ch1-s001"})
    assert got[("m:1", "p1")].n == 1


def docs_with(n_scenes, per_scene, sha="a"):
    return [
        (f"s{i}", {"entries": [{"id": f"box:e{i}:{j}"} for j in range(per_scene)]}, f"{sha}{i}")
        for i in range(n_scenes)
    ]


@pytest.mark.parametrize("n_scenes, per_scene, expected", [(10, 30, 30), (10, 10, 20), (3, 5, 15)])
def test_the_sample_is_ten_percent_at_least_twenty_and_never_more_than_all(
    n_scenes, per_scene, expected
):
    assert len(pr.chapter_sample("ch1", docs_with(n_scenes, per_scene), set())) == expected


def test_the_sample_is_stable_until_pass2_reruns():
    a = pr.chapter_sample("ch1", docs_with(10, 30), set())
    assert a == pr.chapter_sample("ch1", docs_with(10, 30), set())
    assert a != pr.chapter_sample("ch1", docs_with(10, 30, sha="b"), set())


def test_reference_scenes_are_sampled_whole():
    got = pr.chapter_sample("ch1", docs_with(3, 5), {"s0"})
    assert {("s0", f"box:e0:{j}") for j in range(5)} <= got


def test_a_wrong_verdict_sends_the_chapter_to_full_review(scene, data, store, client):
    from fleet_review.sources import load_scenes

    client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "verdicts", "entries": {"orientation": "wrong"}},
    )
    reasons = [i for i in pr.verdict_items(data, load_scenes(data), store) if i.scene == "ch1-s002"]
    assert [(i.stage, i.kind, i.reason) for i in reasons] == [(5, "pass2", FULL)]


FULL = "A sampled entry in this chapter was wrong; review every entry here."


def test_missing_verdicts_on_sampled_entries_are_queued(scene, data, store):
    from fleet_review.sources import load_scenes

    (i,) = [x for x in pr.verdict_items(data, load_scenes(data), store) if x.scene == "ch1-s002"]
    assert (i.stage, i.kind, i.reason) == (5, "pass2", "2 sampled entries need a verdict.")


def test_a_corrupt_pass2_or_reference_file_never_breaks_sampling(scene, data, store, client):
    from fleet_review.sources import load_scenes

    (data / "review" / pr.REFERENCE).write_text("{not json", encoding="utf-8")
    assert pr.verdict_items(data, load_scenes(data), store) is not None
    (scene / "pass2.json").write_text("{not json", encoding="utf-8")
    assert pr.verdict_items(data, load_scenes(data), store) == []
    assert client.get("/").status_code == 200


@pytest.mark.parametrize(
    "n, k", [(0, 0), (1, 1), (19, 19), (20, 20), (199, 20), (200, 20), (201, 21)]
)
def test_the_sample_size_at_its_boundaries(n, k):
    assert len(pr.chapter_sample("ch1", docs_with(1, n), set())) == k


def put_doc(data, scn, n, tag="a"):
    d = data / scn
    d.mkdir(exist_ok=True)
    doc = {**DOC, "scene": scn, "tag": tag}
    doc["entries"] = [{**DOC["entries"][1], "id": f"e{j}", "seq": j} for j in range(n)]
    (d / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")
    return pr.load_v2(d)[1]


def put_verdicts(store, data, scn, entries):
    _, sha = pr.load_v2(data / scn)
    store.add(scn, pr.VERDICT_T, "set", {"model": "m:1", "prompt_version": "pass2-v2",
              "entries": entries}, based_on=sha)  # fmt: skip


def chapter_items(data, store):
    from fleet_review.sources import load_scenes

    return pr.verdict_items(data, load_scenes(data), store)


def picks(data, scn):
    from fleet_review.sources import load_scenes

    return pr.sampled(data, load_scenes(data), scn)


def full_review(items):
    return {i.scene for i in items if i.reason == FULL}


@pytest.fixture
def two_scenes(scene, data, store):
    put_doc(data, "ch1-s001", 30)
    put_doc(data, "ch1-s003", 30)
    return data


def test_a_wrong_verdict_outside_the_sample_still_sends_the_chapter_to_full_review(
    two_scenes, data, store
):
    outside = next(f"e{j}" for j in range(30) if f"e{j}" not in picks(data, "ch1-s001"))
    put_verdicts(store, data, "ch1-s001", {outside: "wrong"})
    assert {"ch1-s001", "ch1-s003"} <= full_review(chapter_items(data, store))


def test_rerunning_another_scene_keeps_a_wrong_verdict_on_an_unchanged_scene(
    two_scenes, data, store
):
    put_verdicts(store, data, "ch1-s001", {"e0": "wrong"})
    put_doc(data, "ch1-s003", 30, tag="b")  # pass 2 ran again on s003 only
    assert "ch1-s001" in full_review(chapter_items(data, store))


def test_rerunning_the_scene_itself_makes_its_wrong_verdict_stale(two_scenes, data, store):
    put_verdicts(store, data, "ch1-s001", {"e0": "wrong"})
    put_doc(data, "ch1-s001", 30, tag="b")
    assert full_review(chapter_items(data, store)) == set()


def test_rerunning_one_scene_only_moves_another_scenes_picks_through_the_cutoff(
    two_scenes, data, store
):
    put_doc(data, "ch1-s001", 50)
    put_doc(data, "ch1-s003", 50)
    before = picks(data, "ch1-s001"), picks(data, "ch1-s003")
    put_doc(data, "ch1-s003", 50, tag="b")
    after = picks(data, "ch1-s001"), picks(data, "ch1-s003")
    assert sum(map(len, before)) == sum(map(len, after))  # k unchanged
    gained, lost = after[0] - before[0], before[0] - after[0]
    assert not (gained and lost)  # s001 only moves one way, with the shared cutoff
    assert len(gained | lost) <= len(before[1] ^ after[1])


def test_a_verdict_outside_correct_wrong_unsure_counts_as_missing(two_scenes, data, store):
    put_doc(data, "ch1-s001", 3)
    put_doc(data, "ch1-s003", 0)
    put_verdicts(store, data, "ch1-s001", {"e0": "bogus", "e1": ["wrong"], "e2": "correct"})
    (i,) = [x for x in chapter_items(data, store) if x.scene == "ch1-s001"]
    assert (i.stage, i.reason) == (5, "2 sampled entries need a verdict.")


def test_unsure_verdicts_are_queued_but_do_not_trigger_full_review(two_scenes, data, store):
    put_doc(data, "ch1-s001", 3)
    put_doc(data, "ch1-s003", 0)
    put_verdicts(store, data, "ch1-s001", {"e0": "unsure", "e1": "correct", "e2": "correct"})
    items = [x for x in chapter_items(data, store) if x.scene == "ch1-s001"]
    assert [(i.stage, i.reason) for i in items] == [(5, "1 unsure verdicts need a decision.")]


def _room(client):
    r = client.get("/scene/ch1-s002/listen")
    assert r.status_code == 200
    return r.text


def test_the_room_header_reads_the_reviewed_state_from_the_store(scene, client):
    html = _room(client)
    assert "class='pill todo'>not reviewed<" in html
    sha = hashlib.sha256((scene / "pass2.json").read_bytes()).hexdigest()
    assert f"data-has-v2='1' data-pass2-sha='{sha}'" in html
    entries = [
        {"id": "orientation", "brief": "Morning.", "full": "Morning in a square."},
        {
            "id": "box:demo_002:3",
            "brief": "A satchel.",
            "full": "A satchel.",
            "importance": "detail",
        },
    ]
    r = client.post("/api/scene/ch1-s002/pass2v2", json={"action": "texts", "entries": entries})
    assert r.status_code == 200, r.text
    html = _room(client)
    assert "class='pill ok'>texts reviewed<" in html and ">not reviewed<" not in html
    assert "id=primary class='btn p'" in html


def test_a_review_of_an_older_pass2_does_not_show_as_reviewed_in_the_room(scene, data, client):
    entries = [
        {"id": "orientation", "brief": "Morning.", "full": "Morning in a square."},
        {
            "id": "box:demo_002:3",
            "brief": "A satchel.",
            "full": "A satchel.",
            "importance": "detail",
        },
    ]
    client.post("/api/scene/ch1-s002/pass2v2", json={"action": "texts", "entries": entries})
    (scene / "pass2.json").write_text(json.dumps({**DOC, "model": "m:2"}), encoding="utf-8")
    assert "class='pill todo'>not reviewed<" in _room(client)


def test_an_unreadable_pass2_json_gets_its_own_reason_in_the_room(scene, client):
    (scene / "pass2.json").write_text("{not json", encoding="utf-8")
    html = _room(client)
    assert "id=primary class='btn p' data-act=play aria-describedby" in html
    assert "pass 2 draft unreadable" in html and "No pass 2 draft" not in html


REVIEW_TEXTS = [
    {"id": "orientation", "brief": "Morning.", "full": "Morning in a square."},
    {
        "id": "box:demo_002:3",
        "brief": "A satchel.",
        "full": "A satchel on the cobbles.",
        "importance": "essential",
    },
]


def review(client, texts=REVIEW_TEXTS, **extra):
    return client.post(
        "/api/scene/ch1-s002/pass2v2", json={"action": "review", "texts": texts, **extra}
    )


def test_review_writes_texts_importance_and_verdicts_in_that_order(scene, store, client):
    r = review(client, importance={"box:demo_002:3": "essential"},
               verdicts={"orientation": "correct", "box:demo_002:3": "unsure"})  # fmt: skip
    assert r.status_code == 200, r.text
    rows = [store.get(i) for i in r.json()["recorded"]]
    assert [c.target for c in rows] == [pr.TEXTS, pr.IMPORTANCE_T, pr.VERDICT_T]
    sha = pr.load_v2(scene)[1]
    assert all(c.based_on == sha for c in rows) and rows[0].made_at == rows[2].made_at
    assert rows[0].kind == "set" and rows[0].value == {
        "entries": REVIEW_TEXTS
    }  # essential differs from the model
    assert rows[1].kind == "set" and rows[1].value["entries"] == {
        "box:demo_002:3": {"model": "detail", "confirmed": "essential"}
    }
    assert rows[2].value == {"model": "m:1", "prompt_version": "pass2-v2",
                             "entries": {"orientation": "correct", "box:demo_002:3": "unsure"},
                             "judged": pr.wording(DOC, rows[0].value)}  # fmt: skip


def test_review_without_importance_or_verdicts_writes_the_texts_row_only(scene, store, client):
    texts = [REVIEW_TEXTS[0], {**REVIEW_TEXTS[1], "importance": "detail"}]
    r = review(client, texts=texts)
    assert r.status_code == 200, r.text
    (c,) = [store.get(i) for i in r.json()["recorded"]]
    assert (
        c.target == pr.TEXTS and c.kind == "confirm"
    )  # unchanged texts confirm, as the texts action does


def test_review_writes_through_add_many_once(scene, store, client, monkeypatch):
    sizes, real = [], store.add_many
    monkeypatch.setattr(store, "add_many", lambda rows: sizes.append(len(rows)) or real(rows))
    monkeypatch.setattr(
        store, "add", lambda *a, **k: pytest.fail("Save review writes through add_many only")
    )
    assert (
        review(
            client, importance={"box:demo_002:3": "essential"}, verdicts={"orientation": "wrong"}
        ).status_code
        == 200
    )
    assert sizes == [3]


@pytest.mark.parametrize(
    "extra",
    [
        {"verdicts": {"orientation": "maybe"}},
        {"verdicts": {"nobody": "correct"}},
        {"verdicts": ["correct"]},
        {"importance": {"orientation": "essential"}},  # not a box or quiet-moment text
        {"importance": {"box:demo_002:3": "detail"}},  # disagrees with the texts' essential
        {"importance": "essential"},
        {
            "texts": [
                {"id": "orientation", "brief": "Morning at box:demo_002:3.", "full": "x"},
                REVIEW_TEXTS[1],
            ]
        },
        {"texts": "x"},
    ],
)
def test_a_bad_part_writes_nothing_not_even_the_texts(scene, store, client, extra):
    body = {
        "action": "review",
        "texts": REVIEW_TEXTS,
        "verdicts": {"orientation": "correct"},
        **extra,
    }
    r = client.post("/api/scene/ch1-s002/pass2v2", json=body)
    assert r.status_code == 400, r.text
    assert store.history("ch1-s002") == []


def test_a_review_with_two_bad_parts_names_both(scene, client):
    r = review(client, importance={"orientation": "essential"}, verdicts={"orientation": "maybe"})
    assert r.status_code == 400
    assert (
        "a verdict is correct, wrong or unsure" in r.text and "every box and silent entry" in r.text
    )


def test_review_verdicts_replace_the_saved_map_so_a_cleared_verdict_clears(scene, store, client):
    review(client, importance={"box:demo_002:3": "essential"},
           verdicts={"orientation": "correct", "box:demo_002:3": "wrong"})  # fmt: skip
    assert review(client, verdicts={"orientation": "correct"}).status_code == 200
    assert store.effective("ch1-s002", pr.VERDICT_T).value["entries"] == {"orientation": "correct"}


def test_the_single_actions_still_work(scene, store, client):
    # the listening room and scripts keep texts, importance and verdicts (merging) as before
    client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "verdicts", "entries": {"orientation": "correct"}},
    )
    client.post(
        "/api/scene/ch1-s002/pass2v2",
        json={"action": "verdicts", "entries": {"box:demo_002:3": "wrong"}},
    )
    assert store.effective("ch1-s002", pr.VERDICT_T).value["entries"] == {
        "orientation": "correct",
        "box:demo_002:3": "wrong",
    }


def test_the_queue_shows_one_pass2_card_per_scene_with_every_reason(scene, data, store):
    from fleet_review.sources import load_scenes

    scenes = load_scenes(data)
    items = pr.scene_cards(
        pr.queue_items(data, scenes, store) + pr.verdict_items(data, scenes, store)
    )
    (card,) = [i for i in items if i.scene == "ch1-s002"]
    assert (card.stage, card.panel, card.kind, card.url) == (
        5,
        "pass2",
        "pass2",
        "/scene/ch1-s002/pass2",
    )
    for said in (IMPORTANCE, TEXTS_WAIT, "Pass 2 flagged this scene: silent-unsure.",
                 "2 sampled entries need a verdict."):  # fmt: skip
        assert said in card.reason


def test_a_file_problem_stays_a_note_beside_the_card():
    from fleet_review.state import QueueItem

    note = QueueItem("s1", "pass2", 0, "Can't read: x", url="/scene/s1", kind="problem")
    a = QueueItem("s1", "pass2", 5, "A.", url="/scene/s1/pass2", kind="pass2")
    b = QueueItem("s1", "pass2", 5, "B.", url="/scene/s1/pass2", kind="pass2")
    other = QueueItem("s2", "bible", 5, "C.", url="/chapter/ch1/bible", kind="bible")
    got = pr.scene_cards([note, a, b, a, other])
    assert [(i.scene, i.stage, i.reason) for i in got] == [
        ("s1", 0, "Can't read: x"),
        ("s2", 5, "C."),
        ("s1", 5, "A. B."),
    ]


def test_several_flags_are_one_sentence(scene, data, store):
    doc = {
        **DOC,
        "flags": [{"flag": "join-low", "reasons": []}, {"flag": "silent-unsure", "reasons": []}],
    }
    (scene / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")
    assert "Pass 2 flagged this scene: join-low, silent-unsure." in reasons_of(
        scene, data, store, "ch1-s002"
    )


# ---- "Edit by hand" from the queue (ADR 0100): ch1-s001 is the fixtures' movie scene, ch1-s002 an in-engine one ----
COULD_NOT = "Pass 2 could not write this scene."


def _failed(data, scene):
    d = data / scene
    d.mkdir(exist_ok=True)
    doc = {"schema": "pass2-failed-v1", "scene": scene, "key": "k", "entries": [{"id": "silent:1"}]}
    (d / "pass2.failed.json").write_text(json.dumps(doc), encoding="utf-8")


def _items(data, store, which):
    from fleet_review.sources import load_scenes

    return [i for i in pr.queue_items(data, load_scenes(data), store) if i.scene == which]


def test_a_failed_movie_scene_gets_an_edit_item(data, store):
    from fleet_review import editor

    _failed(data, "ch1-s001")
    assert (data / "ch1-s001" / editor.FAILED).is_file()
    (item,) = _items(data, store, "ch1-s001")
    assert (item.stage, item.kind, item.panel, item.reason) == (5, "pass2", "pass2", COULD_NOT)
    assert item.url == "/scene/ch1-s001/edit" and item.editable


def test_a_failed_in_engine_scene_gets_an_edit_item_and_a_scene_without_a_failed_file_none(
    data, store
):
    _failed(data, "ch1-s002")  # ADR 0136: the editor serves in-engine scenes too
    (item,) = _items(data, store, "ch1-s002")
    assert item.reason == COULD_NOT and item.url == "/scene/ch1-s002/edit" and item.editable
    assert _items(data, store, "ch1-s001") == []


def test_a_failed_file_beside_a_pass2_json_adds_no_could_not_item(data, store):
    _failed(data, "ch1-s001")
    (data / "ch1-s001" / "pass2.json").write_text(
        json.dumps({"schema": "pass2-v1"}), encoding="utf-8"
    )
    assert _items(data, store, "ch1-s001") == []


def test_a_written_scene_keeps_its_items_and_editable_follows_the_kind(scene, data, store):
    items = _items(data, store, "ch1-s002")
    assert items and COULD_NOT not in {i.reason for i in items}
    assert all(i.editable for i in items)  # in-engine (ADR 0136)
    import dataclasses

    from fleet_review.sources import load_scenes

    scenes = [
        dataclasses.replace(s, kind="leftover") if s.scene == "ch1-s002" else s
        for s in load_scenes(data)
    ]
    left = [i for i in pr.queue_items(data, scenes, store) if i.scene == "ch1-s002"]
    assert left and not any(i.editable for i in left)  # a leftover has no editor
    movie = dict(DOC, scene="ch1-s001", kind="movie")
    movie["entries"] = [e for e in DOC["entries"] if e["type"] != "orientation"]
    (data / "ch1-s001").mkdir(exist_ok=True)
    (data / "ch1-s001" / "pass2.json").write_text(json.dumps(movie), encoding="utf-8")
    got = _items(data, store, "ch1-s001")
    assert got and all(i.editable for i in got) and COULD_NOT not in {i.reason for i in got}


# ---- drafts (ADR 0107) ----
UNFINISHED = [
    {"id": "orientation", "brief": "x" * 500, "full": "Morning in a square."},
    {**REVIEW_TEXTS[1], "brief": "A bag.", "importance": None},
]


def save_draft(client, texts=UNFINISHED, **extra):
    return client.post(
        "/api/scene/ch1-s002/pass2v2", json={"action": "draft", "texts": texts, **extra}
    )


def test_an_unfinished_review_is_kept_as_a_draft_of_only_what_changed(scene, store, client):
    r = save_draft(client)
    assert r.status_code == 200, r.text
    assert [c.target for c in store.history("ch1-s002")] == [pr.DRAFT_T]
    assert pr.draft_entries(store, "ch1-s002", pr.load_v2(scene)[1]) == {
        "orientation": {"brief": "x" * 500},
        "box:demo_002:3": {"brief": "A bag."},
    }
    html = page(client)
    assert "x" * 500 in html and ">A bag.</textarea>" in html
    assert "class='pill todo'>in progress<" in html and "data-draft=1" in html


def test_a_draft_never_reaches_the_queue_or_the_export(scene, data, store, client):
    from fleet_review.sources import load_scenes

    save_draft(client)
    assert TEXTS_WAIT in {i.reason for i in pr.queue_items(data, load_scenes(data), store)}
    assert export._scene_card_for(data, "ch1-s002", store) == export.NOT_REVIEWED
    sha = pr.load_v2(scene)[1]
    assert pr.effective_on(store, "ch1-s002", pr.TEXTS, sha) == (None, False)
    assert pr.effective_on(store, "ch1-s002", pr.IMPORTANCE_T, sha) == (None, False)


def test_a_draft_after_a_review_leaves_the_review_in_effect(scene, store, client):
    review(client, importance={"box:demo_002:3": "essential"})
    save_draft(client)
    assert store.effective("ch1-s002", pr.TEXTS).value == {"entries": REVIEW_TEXTS}
    confirmed = store.effective("ch1-s002", pr.IMPORTANCE_T).value["entries"]
    assert confirmed["box:demo_002:3"]["confirmed"] == "essential"
    draft = pr.draft_entries(store, "ch1-s002", pr.load_v2(scene)[1])
    assert draft["box:demo_002:3"] == {"brief": "A bag.", "importance": None}
    assert "data-saved" not in page(client)  # the draft cleared the importance


def test_a_finished_review_clears_the_draft_and_undoing_it_brings_the_draft_back(
    scene, store, client
):
    sha = pr.load_v2(scene)[1]
    save_draft(client)
    r = review(client, importance={"box:demo_002:3": "essential"})
    assert r.status_code == 200, r.text
    assert pr.draft_entries(store, "ch1-s002", sha) == {}
    assert "data-draft=0" in page(client)
    for i in reversed(r.json()["recorded"]):
        assert client.post(f"/api/correction/{i}/revert").status_code == 200
    assert pr.draft_entries(store, "ch1-s002", sha)["box:demo_002:3"] == {"brief": "A bag."}


def test_a_later_edit_in_the_room_shows_through_a_draft_of_another_text(scene, store, client):
    save_draft(client, texts=[REVIEW_TEXTS[0], UNFINISHED[1]])
    later = [{**REVIEW_TEXTS[0], "brief": "Dawn."}, REVIEW_TEXTS[1]]
    r = client.post("/api/scene/ch1-s002/pass2v2", json={"action": "texts", "entries": later})
    assert r.status_code == 200, r.text
    html = page(client)
    assert ">Dawn.</textarea>" in html and ">A bag.</textarea>" in html


def test_a_draft_s_verdicts_count_at_once(scene, store, client):
    r = save_draft(client, texts=REVIEW_TEXTS[:1] + [{**REVIEW_TEXTS[1], "importance": None}],
                   verdicts={"orientation": "wrong"})  # fmt: skip
    assert r.status_code == 200, r.text
    assert [c.target for c in store.history("ch1-s002")] == [
        pr.VERDICT_T
    ]  # no text changed: no draft
    assert store.effective("ch1-s002", pr.VERDICT_T).value["entries"] == {"orientation": "wrong"}


def test_a_draft_on_an_older_pass2_is_not_shown(scene, client):
    save_draft(client)
    (scene / "pass2.json").write_text(json.dumps({**DOC, "key": "k2"}), encoding="utf-8")
    html = page(client)
    assert "data-draft=0" in html and "A bag." not in html


@pytest.mark.parametrize(
    "texts",
    [
        None,
        "x",
        [1, 2],
        REVIEW_TEXTS[:1],
        [REVIEW_TEXTS[0], REVIEW_TEXTS[0]],
        [REVIEW_TEXTS[0], {**REVIEW_TEXTS[1], "id": "box:demo_002:9"}],
        [REVIEW_TEXTS[0], {**REVIEW_TEXTS[1], "brief": 3}],
        [REVIEW_TEXTS[0], {**REVIEW_TEXTS[1], "importance": "vital"}],
        [REVIEW_TEXTS[0], {**REVIEW_TEXTS[1], "importance": ["essential"]}],
    ],
)
def test_a_malformed_draft_writes_nothing(scene, store, client, texts):
    assert save_draft(client, texts=texts).status_code == 400
    assert store.history("ch1-s002") == []


def test_a_wrong_verdict_in_another_scene_makes_every_text_ask(
    scene, data, store, client, monkeypatch
):
    from fleet_review.sources import load_scenes

    monkeypatch.setattr(pr, "sampled", lambda *a: {"orientation"})  # the box is outside the sample

    scenes = load_scenes(data)
    assert not pr.wrong_elsewhere(data, scenes, store, "ch1-s002")
    other = data / "ch1-s001"
    other.mkdir(exist_ok=True)
    (other / "pass2.json").write_text(json.dumps({**DOC, "scene": "ch1-s001"}), encoding="utf-8")
    sha = pr.load_v2(other)[1]
    store.add("ch1-s001", pr.VERDICT_T, "set", {"entries": {"orientation": "wrong"}}, based_on=sha)
    assert pr.wrong_elsewhere(data, scenes, store, "ch1-s002")
    assert not pr.wrong_elsewhere(
        data, scenes, store, "ch1-s001"
    )  # its own: the page sees that itself
    html = page(client)
    assert "data-wrong-elsewhere=1" in html and "2 need a verdict." in html
    assert "class='p2-answer p2-ver' hidden" not in html


def test_only_sampled_texts_ask_for_a_verdict(scene, client, monkeypatch):
    monkeypatch.setattr(pr, "sampled", lambda *a: {"orientation"})
    html = page(client)
    assert html.count("class='p2-answer p2-ver' hidden") == 1
    assert "1 needs an importance, 1 needs a verdict." in html


FIXED = {**REVIEW_TEXTS[0], "brief": "Dawn."}
OPEN_BOX = {**REVIEW_TEXTS[1], "importance": None}


def test_a_correct_for_a_drafted_fix_waits_so_the_old_wrong_text_is_not_exported(
    scene, data, store, client
):
    review(client, importance={"box:demo_002:3": "essential"}, verdicts={"orientation": "wrong"})
    assert save_draft(client, [FIXED, OPEN_BOX], verdicts={"orientation": "correct"}).is_success
    assert export._scene_card_for(data, "ch1-s002", store) == "an entry is marked wrong"
    assert "data-v=correct aria-pressed=true data-saved" in page(client)  # the page still shows it
    # a later save that changes no verdict keeps the held one
    assert save_draft(client, [{**FIXED, "full": "Dawn in a square."}, OPEN_BOX]).is_success
    assert "data-v=correct aria-pressed=true data-saved" in page(client)
    assert export._scene_card_for(data, "ch1-s002", store) == "an entry is marked wrong"
    r = review(client, [FIXED, REVIEW_TEXTS[1]], importance={"box:demo_002:3": "essential"},
               verdicts={"orientation": "correct"})  # fmt: skip
    assert r.is_success, r.text
    card = export._scene_card_for(data, "ch1-s002", store)
    assert card["entries"][0]["brief"] == "Dawn."


def test_a_new_wrong_on_a_drafted_text_counts_at_once(scene, store, client):
    assert save_draft(client, [FIXED, OPEN_BOX], verdicts={"orientation": "wrong"}).is_success
    assert store.effective("ch1-s002", pr.VERDICT_T).value["entries"] == {"orientation": "wrong"}


def base_of(client):
    return page(client).split("data-base='")[1].split("'")[0]


@pytest.mark.parametrize("action", ["review", "draft"])
def test_a_page_opened_before_another_change_cannot_write_over_it(scene, store, client, action):
    base = base_of(client)
    later = [FIXED, REVIEW_TEXTS[1]]
    client.post("/api/scene/ch1-s002/pass2v2", json={"action": "texts", "entries": later})
    send = review if action == "review" else save_draft
    r = send(client, REVIEW_TEXTS, base=base)
    assert r.status_code == 409 and len(store.history("ch1-s002")) == 1
    r = send(client, REVIEW_TEXTS, base=base_of(client))
    assert r.is_success and r.json()["base"] == base_of(client)


def test_a_page_opened_before_pass_2_ran_again_cannot_write(scene, store, client):
    base = base_of(client)
    (scene / "pass2.json").write_text(json.dumps({**DOC, "key": "k2"}), encoding="utf-8")
    assert save_draft(client, base=base).status_code == 409
    assert store.history("ch1-s002") == []


def test_undoing_only_the_review_s_texts_from_history_brings_the_draft_back(scene, store, client):
    sha = pr.load_v2(scene)[1]
    save_draft(client)
    r = review(client, importance={"box:demo_002:3": "essential"})
    assert pr.draft_entries(store, "ch1-s002", sha) == {}
    client.post(f"/api/correction/{r.json()['recorded'][0]}/revert")
    assert pr.draft_entries(store, "ch1-s002", sha)["orientation"] == {"brief": "x" * 500}


def test_a_draft_on_an_older_pass2_is_announced_until_a_new_one_is_saved(scene, client):
    save_draft(client)
    assert "Unfinished draft." not in page(client)
    (scene / "pass2.json").write_text(json.dumps({**DOC, "key": "k2"}), encoding="utf-8")
    assert "Unfinished draft." in page(client)
    save_draft(client)
    assert "Unfinished draft." not in page(client)


def wrong_then_fixed_in_a_draft(client):
    review(client, importance={"box:demo_002:3": "essential"}, verdicts={"orientation": "wrong"})
    save_draft(client, [FIXED, OPEN_BOX], verdicts={"orientation": "correct"})


def card_of(data, store):
    return export._scene_card_for(data, "ch1-s002", store)


def revert(client, i):
    r = client.post(f"/api/correction/{i}/revert")
    assert r.is_success, r.text


def test_undoing_the_fix_s_texts_never_exports_the_old_wrong_text(scene, data, store, client):
    wrong_then_fixed_in_a_draft(client)
    r = review(client, [FIXED, REVIEW_TEXTS[1]], importance={"box:demo_002:3": "essential"})
    assert card_of(data, store)["entries"][0]["brief"] == "Dawn."  # the Correct came along
    revert(client, r.json()["recorded"][0])
    assert card_of(data, store) == "an entry is marked wrong"


def test_typing_the_wrong_wording_back_takes_its_wrong_back(scene, data, store, client):
    wrong_then_fixed_in_a_draft(client)
    r = save_draft(client, [REVIEW_TEXTS[0], OPEN_BOX])
    assert r.json()["verdicts"] == {"orientation": "wrong"}
    assert card_of(data, store) == "an entry is marked wrong"


def test_a_correct_text_edited_in_the_room_asks_again(scene, data, store, client):
    review(client, importance={"box:demo_002:3": "essential"}, verdicts={"orientation": "correct"})
    client.post("/api/scene/ch1-s002/pass2v2", json={"action": "texts", "entries": [FIXED, REVIEW_TEXTS[1]]})  # fmt: skip
    assert "data-v=correct aria-pressed=true" not in page(client)


def test_a_verdict_row_without_its_wording_still_counts(scene, data, store, client):
    sha = pr.load_v2(scene)[1]
    review(client, importance={"box:demo_002:3": "essential"})
    store.add("ch1-s002", pr.VERDICT_T, "set", {"entries": {"orientation": "wrong"}}, based_on=sha)
    assert card_of(data, store) == "an entry is marked wrong"
    store.add("ch1-s002", pr.VERDICT_T, "set", {"entries": {"orientation": "correct"}}, based_on=sha)  # fmt: skip
    assert "entries" in card_of(data, store)


def test_a_draft_never_comes_back_over_newer_finished_texts(scene, store, client):
    sha = pr.load_v2(scene)[1]
    save_draft(client, [FIXED, OPEN_BOX])
    first = review(client, importance={"box:demo_002:3": "essential"}).json()["recorded"][0]
    second = review(client, [{**FIXED, "brief": "Noon."}, REVIEW_TEXTS[1]]).json()["recorded"][0]
    revert(client, first)
    assert pr.draft_entries(store, "ch1-s002", sha) == {}  # "Noon." is newer and stands
    revert(client, second)
    assert pr.draft_entries(store, "ch1-s002", sha) != {}


def test_history_s_undo_of_the_revert_puts_the_draft_away_again(scene, store, client):
    sha = pr.load_v2(scene)[1]
    save_draft(client, [FIXED, OPEN_BOX])
    first = review(client, importance={"box:demo_002:3": "essential"}).json()["recorded"][0]
    back = store.revert(first)
    assert pr.draft_entries(store, "ch1-s002", sha) != {}
    store.undo_revert(back.id)
    assert pr.draft_entries(store, "ch1-s002", sha) == {}


def test_a_room_save_after_the_draft_came_back_does_not_put_it_away(scene, store, client):
    sha = pr.load_v2(scene)[1]
    save_draft(client, [FIXED, OPEN_BOX])
    revert(client, review(client, importance={"box:demo_002:3": "essential"}).json()["recorded"][0])
    later = [REVIEW_TEXTS[0], {**REVIEW_TEXTS[1], "brief": "A pouch."}]
    client.post("/api/scene/ch1-s002/pass2v2", json={"action": "texts", "entries": later})
    assert pr.draft_entries(store, "ch1-s002", sha)["orientation"] == {"brief": "Dawn."}


def test_a_finished_review_on_the_new_pass2_ends_the_old_draft_s_note(scene, client):
    save_draft(client)
    (scene / "pass2.json").write_text(json.dumps({**DOC, "key": "k2"}), encoding="utf-8")
    assert "Unfinished draft." in page(client)
    review(client, importance={"box:demo_002:3": "essential"})
    assert "Unfinished draft." not in page(client)


def test_a_wrong_stands_after_a_room_edit_until_the_new_wording_is_judged(
    scene, data, store, client
):
    review(client, importance={"box:demo_002:3": "essential"}, verdicts={"orientation": "wrong"})
    client.post("/api/scene/ch1-s002/pass2v2", json={"action": "texts", "entries": [FIXED, REVIEW_TEXTS[1]]})  # fmt: skip
    assert card_of(data, store) == "an entry is marked wrong"
    client.post("/api/scene/ch1-s002/pass2v2", json={"action": "verdicts", "entries": {"orientation": "correct"}})  # fmt: skip
    assert card_of(data, store)["entries"][0]["brief"] == "Dawn."


def finish(client, brief, verdict=None):
    """One finished Save of the orientation; verdict None: the answer on the page is left as it is."""
    extra = {} if verdict is None else {"verdicts": {"orientation": verdict}}
    r = review(client, [{**REVIEW_TEXTS[0], "brief": brief}, REVIEW_TEXTS[1]],
               importance={"box:demo_002:3": "essential"}, **extra)  # fmt: skip
    assert r.is_success, r.text
    return r.json()


def room(client, brief):
    later = [{**REVIEW_TEXTS[0], "brief": brief}, REVIEW_TEXTS[1]]
    client.post("/api/scene/ch1-s002/pass2v2", json={"action": "texts", "entries": later})


@pytest.mark.parametrize("how", ["pressed", "carried", "draft", "room"])
def test_a_wrong_wording_typed_back_is_wrong_however_it_became_so(scene, data, store, client, how):
    finish(client, "Morning.", "wrong")
    if how == "pressed":
        finish(client, "Dawn.", "correct")
        finish(client, "Noon.", "wrong")
    elif how == "carried":
        finish(client, "Noon.")
    elif how == "draft":
        save_draft(client, [{**REVIEW_TEXTS[0], "brief": "Noon."}, OPEN_BOX])
    else:
        room(client, "Noon.")
    finish(client, "Dusk.", "correct")
    assert finish(client, "Noon.")["verdicts"] == {"orientation": "wrong"}
    assert card_of(data, store) == "an entry is marked wrong"


def test_a_wrong_row_without_its_wording_is_found_when_its_text_is_typed_back(
    scene, data, store, client
):
    finish(client, "Noon.")
    store.add("ch1-s002", pr.VERDICT_T, "set", {"entries": {"orientation": "wrong"}},
              based_on=pr.load_v2(scene)[1])  # fmt: skip
    finish(client, "Dusk.", "correct")
    assert finish(client, "Noon.")["verdicts"] == {"orientation": "wrong"}


def test_the_page_s_undo_keeps_the_draft_away_from_newer_room_texts(scene, store, client):
    save_draft(client, [FIXED, OPEN_BOX])
    recorded = review(client, importance={"box:demo_002:3": "essential"}).json()["recorded"]
    room(client, "Room.")
    for i in reversed(recorded):
        revert(client, i)
    assert pr.draft_entries(store, "ch1-s002", pr.load_v2(scene)[1]) == {}


def test_undoing_a_draft_save_goes_back_to_the_draft_before_it(scene, store, client):
    sha = pr.load_v2(scene)[1]
    first = save_draft(client, [FIXED, OPEN_BOX]).json()["recorded"][0]
    second = save_draft(client, [{**FIXED, "brief": "Noon."}, OPEN_BOX]).json()["recorded"][0]
    revert(client, second)
    assert pr.draft_entries(store, "ch1-s002", sha)["orientation"] == {"brief": "Dawn."}
    revert(client, first)
    assert pr.draft_entries(store, "ch1-s002", sha) == {}


def test_a_wrong_whose_fix_is_a_draft_still_asks_for_every_text(scene, client):
    wrong_then_fixed_in_a_draft(client)
    assert "data-wrong-elsewhere=1" in page(client)
    assert finish(client, "Dawn.", "correct")["wrong_elsewhere"] is False
    assert "data-wrong-elsewhere=0" in page(client)


@pytest.mark.parametrize("seed", range(40))
def test_no_order_of_saves_and_undos_exports_a_wording_last_called_wrong(
    scene, data, store, client, seed
):
    """Random drafts, reviews, room saves and undone texts on two entries. bad: every (entry, brief) whose last
    answer, pressed or shown on it, was Wrong. The export must never hold one."""
    rnd, sha, bad, steps = random.Random(seed), pr.load_v2(scene)[1], set(), []
    ids, doc = [t["id"] for t in REVIEW_TEXTS], pr.load_v2(scene)[0]

    def shown():
        return pr.verdicts_on(store, "ch1-s002", sha, pr.page_wording(store, "ch1-s002", doc, sha))

    for _ in range(14):
        texts = [{**t, "brief": rnd.choice(["Dawn.", "Noon.", "Dusk."])} for t in REVIEW_TEXTS]
        does = rnd.choice(["draft", "review", "review", "room", "undo"])
        if does == "undo":
            gone = {c.supersedes for c in store.history("ch1-s002") if c.kind == "revert"}
            rows = [c.id for c in store.history("ch1-s002") if c.kind != "revert" and c.id not in gone
                    and c.target in (pr.TEXTS, pr.DRAFT_T)]  # fmt: skip
            if rows:
                steps.append((does, rnd.choice(rows)))
                revert(client, steps[-1][1])
        elif does == "room":
            steps.append((does, [t["brief"] for t in texts]))
            client.post("/api/scene/ch1-s002/pass2v2", json={"action": "texts", "entries": texts})
            words = pr.effective_wording(store, "ch1-s002", doc, sha)
            now = pr.verdicts_on(store, "ch1-s002", sha, words)
            bad |= {(t["id"], t["brief"]) for t in texts if now.get(t["id"]) == "wrong"}
        else:
            was = shown()
            new = {i: rnd.choice([was.get(i), "correct", "wrong"]) for i in ids}
            new = {i: v for i, v in new.items() if v}
            extra = {"verdicts": new} if new != was else {}
            if does == "review":
                r = review(client, texts, importance={ids[1]: "essential"}, **extra)
            else:
                r = save_draft(client, [texts[0], {**texts[1], "importance": None}], **extra)
            assert r.is_success, r.text
            steps.append((does, [t["brief"] for t in texts], extra))
            for t in texts:
                i, at = t["id"], (t["id"], t["brief"])
                if new.get(i) != was.get(i):
                    (bad.add if new.get(i) == "wrong" else bad.discard)(at)
                elif r.json()["verdicts"].get(i) == "wrong":
                    bad.add(at)
        card = card_of(data, store)
        if isinstance(card, dict):
            out = {(i, e["brief"]) for i, e in zip(ids, card["entries"], strict=True)}
            assert not out & bad, steps


# ---- flags after a review: the queue's sentence goes with the review, the timing ones follow the edited texts ----
def _silent(n, brief, importance="detail", fits=10):
    return {"id": f"silent:{n}", "seq": n + 2, "type": "silent", "after": None, "offset": 1.0, "room": 1.5,
            "fits_chars": fits, "shots": [1], "importance": importance, "brief": brief, "full": brief}  # fmt: skip


FLAGGED = {
    **DOC,
    "flags": [
        {"flag": "join-low", "reasons": ["shot 2 starts 0.1 s from line demo_002:3's boundary"]},
        {"flag": "pause-needed", "reasons": ["silent:1: the brief needs 2.0 s; the room is 1.5 s"]},
        {"flag": "gap-overflow", "reasons": ["silent:2: the brief needs 2.0 s; the room is 1.5 s"]},
    ],
    "entries": [*DOC["entries"], _silent(1, "x" * 11, "essential"), _silent(2, "y" * 11)],
}
ALL_THREE = "Pass 2 flagged this scene: join-low, pause-needed, gap-overflow."


def _flagged(scene, doc=FLAGGED) -> str:
    (scene / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")
    return pr.load_v2(scene)[1]


def _said(scene, data, store):
    return {r for r in reasons_of(scene, data, store, "ch1-s002") if r.startswith("Pass 2 flagged")}


def _draft(store, sha, entries):
    store.add("ch1-s002", pr.DRAFT_T, "set", {"entries": entries}, based_on=sha)


def test_reviewing_the_texts_clears_the_flags_and_undoing_it_brings_them_back(scene, data, store):
    sha = _flagged(scene)
    assert _said(scene, data, store) == {ALL_THREE}
    c = store.add("ch1-s002", pr.TEXTS, "set", {"entries": FLAGGED["entries"]}, based_on=sha)
    assert _said(scene, data, store) == set()
    store.revert(c.id)
    assert _said(scene, data, store) == {ALL_THREE}


def test_a_new_pass_2_run_brings_the_flags_back(scene, data, store):
    sha = _flagged(scene)
    store.add("ch1-s002", pr.TEXTS, "set", {"entries": FLAGGED["entries"]}, based_on=sha)
    _flagged(scene, {**FLAGGED, "key": "k2"})
    assert _said(scene, data, store) == {ALL_THREE}


def test_a_draft_that_shortens_a_brief_drops_its_timing_flag(scene, data, store):
    sha = _flagged(scene)
    _draft(store, sha, {"silent:1": {"brief": "x" * 10}})  # exactly the room: it fits
    assert _said(scene, data, store) == {"Pass 2 flagged this scene: join-low, gap-overflow."}


def test_a_draft_that_lengthens_a_brief_adds_a_timing_flag(scene, data, store):
    sha = _flagged(scene, {**FLAGGED, "flags": [], "entries": [*DOC["entries"], _silent(1, "x")]})
    assert _said(scene, data, store) == set()
    _draft(store, sha, {"silent:1": {"brief": "x" * 11}})
    assert _said(scene, data, store) == {"Pass 2 flagged this scene: gap-overflow."}


def test_a_draft_s_importance_decides_which_timing_flag(scene, data, store):
    sha = _flagged(scene)
    _draft(store, sha, {"silent:1": {"importance": "detail"}})
    assert _said(scene, data, store) == {"Pass 2 flagged this scene: join-low, gap-overflow."}


def test_a_timing_flag_the_queue_cannot_recheck_stays(scene, data, store):
    line = {"flag": "gap-overflow", "reasons": ["line demo_002:3: the brief needs 3 s"]}
    _flagged(scene, {**DOC, "flags": [line]})
    assert _said(scene, data, store) == {"Pass 2 flagged this scene: gap-overflow."}


def test_the_page_warns_beside_a_brief_longer_than_its_room_even_once_reviewed(
    scene, client, store
):
    entries = [*DOC["entries"], _silent(1, "x" * 11), _silent(2, "y" * 10)]
    sha = _flagged(scene, {**FLAGGED, "entries": entries})
    store.add("ch1-s002", pr.TEXTS, "set", {"entries": entries}, based_on=sha)
    html = page(client)
    one = html[html.index("id=p2-t-3 ") : html.index("id=p2-t-4 ")]
    two = html[html.index("id=p2-t-4 ") :]
    assert "data-fits=10" in one and "<p class='note p2-room'>" in one
    assert "The brief may run into the next voice." in one
    assert "<p class='note p2-room' hidden>" in two  # it fits: there for pass2.js to show
    assert "p2-room" not in html[html.index("id=p2-t-1 ") : html.index("id=p2-t-3 ")]


def _cue(n, brief, after):
    return {"id": f"silent:{n}", "seq": n + 2, "type": "silent", "after": None, "shot_at": 4.0, "at": 6.2,
            "silence_after": after, "shots": [1], "importance": "detail", "brief": brief, "full": brief}  # fmt: skip


def test_the_page_says_the_silence_after_a_movie_cue_and_never_warns_about_its_length(
    scene, client, store
):
    # ADR 0115: a movie cue has no room; its silence is information, so no length warning either
    entries = [*DOC["entries"], _cue(1, "x" * 300, 1.3), _cue(2, "y" * 5, 10.0)]
    sha = _flagged(scene, {**FLAGGED, "entries": entries})
    store.add("ch1-s002", pr.TEXTS, "set", {"entries": entries}, based_on=sha)
    html = page(client)
    one = html[html.index("id=p2-t-3 ") : html.index("id=p2-t-4 ")]
    two = html[html.index("id=p2-t-4 ") :]
    assert "1.3 s of silence after" in one and "10 s of silence after" in two
    assert "room for" not in html and "p2-room" not in one + two and "data-fits" not in one + two


def test_the_page_tells_a_setup_flag_and_a_cue_over_speech_flag_in_words(scene, client):
    flags = [{"flag": "setup", "reasons": ["card full is 3 sentences; at most 2"]},
             {"flag": "cue-over-speech", "reasons": ["silent:1 sits at the end of the line speaking over its shot"]}]  # fmt: skip
    _flagged(scene, {**DOC, "flags": flags})
    html = page(client)
    about = html[html.index("About this draft") :]
    assert "keep the setup, move the rest to the recap" in about
    assert "sits at the end of that line, not in a silence" in about
    assert "Pass 2 flagged" not in about  # neither falls back to the generic wording
