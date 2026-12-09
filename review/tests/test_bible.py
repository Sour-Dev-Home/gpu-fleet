import hashlib
import json

import pytest
from conftest import BASE, PORT, TOKEN
from fastapi.testclient import TestClient
from fleet_review import bible, pass2rules
from fleet_review.app import create_app
from fleet_review.media import Media
from test_listen import make_client, room  # noqa: F401  (fixtures: the listening room's chapter)


@pytest.fixture
def client(data, store):
    """conftest's client with a script table (empty): the bible's checks and Confirm need one (final review I4)."""
    (data / "table").mkdir()
    (data / "table" / "script-table.jsonl").write_text("", encoding="utf-8")
    app = create_app(data, TOKEN, PORT, store=store, media=Media(data, run=lambda argv: None),
                     table=data / "table")  # fmt: skip
    c = TestClient(app, base_url=BASE, raise_server_exceptions=False)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    return c


@pytest.fixture
def tableless(data, store):
    app = create_app(data, TOKEN, PORT, store=store, media=Media(data, run=lambda argv: None))
    c = TestClient(app, base_url=BASE, raise_server_exceptions=False)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    return c


ENTS = [
    {
        "id": "char-01",
        "kind": "character",
        "label": "the courier",
        "full": "A courier in a red scarf.",
        "speaker": None,
        "first": {"scene": "ch1-s002", "shot": 2},
        "appearances": [{"scene": "ch1-s002", "shots": [2]}],
    },
    {
        "id": "char-02",
        "kind": "character",
        "label": "the woman in red",
        "full": "A woman in a red scarf.",
        "speaker": None,
        "first": {"scene": "ch1-s003", "shot": 1},
        "appearances": [{"scene": "ch1-s003", "shots": [1]}],
    },
]
ORDER = ["ch1-s001", "ch1-s002", "ch1-s003"]
IDS = {e["id"] for e in ENTS}


def draft(folder, entities=ENTS, skipped=None, method=None):
    folder.mkdir(parents=True, exist_ok=True)
    doc = {
        **({"method": method} if method else {}),
        "schema": "bible-v1",
        "chapter": "ch1",
        "inputs_sha256": "x",
        "model": "m:1",
        "model_digest": "d",
        "reference": None,
        "entities": entities,
    }
    if skipped is not None:
        doc["skipped"] = skipped
    (folder / bible.DRAFT).write_text(json.dumps(doc), encoding="utf-8")


def test_merge_keeps_the_first_id_and_unions_appearances():
    got = bible.merge(ENTS, keep="char-01", drop="char-02", scene_order=ORDER)
    assert [e["id"] for e in got] == ["char-01"]
    assert got[0]["appearances"] == [
        {"scene": "ch1-s002", "shots": [2]},
        {"scene": "ch1-s003", "shots": [1]},
    ]
    assert got[0]["first"] == {"scene": "ch1-s002", "shot": 2}


def test_split_moves_scenes_to_a_new_code_numbered_entity():
    merged = bible.merge(ENTS, keep="char-01", drop="char-02", scene_order=ORDER)
    got = bible.split(merged, "char-01", ["ch1-s003"], scene_order=ORDER, used=IDS)
    # char-02 existed in the draft, so the new entity is char-03: an id is never reused
    assert [(e["id"], e["first"]["scene"]) for e in got] == [
        ("char-01", "ch1-s002"),
        ("char-03", "ch1-s003"),
    ]
    assert got[1]["label"] != got[0]["label"]  # labels stay unique until the maintainer edits them


def test_an_edit_and_a_confirm_write_bible_json_and_log_against_the_draft(tmp_path, store):
    folder = tmp_path / "ch1"
    draft(folder)
    st = bible.bible_state(folder, "ch1", store)
    assert st.confirmed is False and st.edited is False
    ents = bible.edit(
        st.entities, "char-01", "the courier", "A courier, a satchel at her hip.", None
    )
    store.add("ch1", bible.TARGET, "set", ents, based_on=st.draft_sha)
    st = bible.bible_state(folder, "ch1", store)
    assert st.edited is True and st.entities[0]["full"] == "A courier, a satchel at her hip."
    out = bible.confirm(folder, st, st.entities)
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["draft_sha256"] == st.draft_sha and doc["entities"][0]["full"].startswith(
        "A courier, a satchel"
    )
    assert bible.bible_state(folder, "ch1", store).confirmed is True


def test_a_confirm_row_after_an_edit_keeps_the_edit(tmp_path, store):
    folder = tmp_path / "ch1"
    draft(folder)
    st = bible.bible_state(folder, "ch1", store)
    ents = bible.edit(st.entities, "char-01", "the courier", "Edited text.", None)
    store.add("ch1", bible.TARGET, "set", ents, based_on=st.draft_sha)
    store.add("ch1", bible.TARGET, "confirm", ents, based_on=st.draft_sha)
    st = bible.bible_state(folder, "ch1", store)
    assert st.edited is True and st.entities[0]["full"] == "Edited text."


def test_an_edit_after_confirm_makes_the_bible_unconfirmed_again(tmp_path, store):
    folder = tmp_path / "ch1"
    draft(folder)
    st = bible.bible_state(folder, "ch1", store)
    bible.confirm(folder, st, st.entities)
    ents = bible.edit(st.entities, "char-01", "the courier", "Changed afterwards.", None)
    store.add("ch1", bible.TARGET, "set", ents, based_on=st.draft_sha)
    assert bible.bible_state(folder, "ch1", store).confirmed is False


def test_a_new_draft_makes_old_edits_stale_and_the_bible_unconfirmed(tmp_path, store):
    folder = tmp_path / "ch1"
    draft(folder)
    st = bible.bible_state(folder, "ch1", store)
    bible.confirm(folder, st, st.entities)
    draft(folder, ENTS[:1])  # fleet-pass2 bible ran again
    st = bible.bible_state(folder, "ch1", store)
    assert st.confirmed is False and len(st.entities) == 1


def test_problems_refuse_a_name_and_an_unknown_speaker():
    names = [{"speaker": "Ilse", "box": "???", "forms": [], "shown_from": None}]
    ents = bible.edit(ENTS, "char-01", "Ilse", "A courier.", "Nobody")
    got = bible.problems(
        ents,
        names,
        [{"speakerName": "Ilse"}],
        [],
        {"script_run_words": 6, "bible_label_cap": 40, "bible_full_cap": 200},
    )
    assert any("name" in p for p in got) and any("speaker" in p for p in got)


def test_problems_refuse_two_entities_linked_to_one_speaker():
    # the same person split in two by the model, each linked to the same name: pass 2 would describe two people
    names = [{"speaker": "Ilse", "box": "???", "forms": [], "shown_from": None}]
    ents = bible.edit(ENTS, "char-01", "the courier", "A courier.", "Ilse")
    ents = bible.edit(ents, "char-02", "the runner", "A runner.", "Ilse")
    cfg = {"script_run_words": 6, "bible_label_cap": 40, "bible_full_cap": 200}
    got = bible.problems(ents, names, [], [], cfg)
    assert any("char-01" in p and "char-02" in p and "merge" in p for p in got), got
    one = bible.edit(ents, "char-02", "the runner", "A runner.", None)
    assert bible.problems(one, names, [], [], cfg) == []


CFG = {"script_run_words": 6, "bible_label_cap": 40, "bible_full_cap": 200}
HERO = {"speaker": "<HERO_NAME>", "box": "???", "forms": [], "shown_from": None}
# names.json as the namer writes it: the speaker is the default name, the box and a form are the token
HERO_BOX = {"speaker": "Joker", "box": "<HERO_NAME>", "forms": ["<HERO_NAME>"], "shown_from": None}


def _sp(speaker, box, forms=()):
    return {"speaker": speaker, "box": box, "forms": list(forms), "shown_from": None}


def test_speaker_labels_suggest_a_role_box_and_nothing_else():
    names = [
        _sp("Ilse", "Aged Lord"),  # a role shown before the name: "the aged lord"
        _sp("Tam", "???"),  # unknown: nothing to say
        _sp("Pell", "..."),  # punctuation only
        _sp("Rook", "rook"),  # the box is the name itself
        _sp("Vey", "Vey the Elder", ["Vey the Elder"]),  # the box is a form of the name
        _sp("Oda", "<HERO_NAME>'s friend"),  # a token
        _sp("Ula", "A" * 40),  # "the " + 40 letters is over the 40-character cap
        # a role that is itself a table speaker: the label guard refuses it
        _sp("Gil", "Resting Soldier"),
        _sp("Bram", ""),
        HERO,
        HERO_BOX,
    ]
    rows = [{"speakerName": "Resting Soldier"}]
    got = bible.speaker_labels(ENTS, names, rows, [], CFG)
    assert got["Ilse"] == {"suggest": "the aged lord", "locked": None}
    for s in ("Tam", "Pell", "Rook", "Vey", "Oda", "Ula", "Gil", "Bram"):
        assert got[s] == {"suggest": None, "locked": None}, s
    assert got["<HERO_NAME>"] == {"suggest": None, "locked": "the protagonist"}
    # the token in the box (as the namer writes it): the protagonist too
    assert got["Joker"] == {"suggest": None, "locked": "the protagonist"}


def test_every_speaker_label_suggestion_passes_the_label_checks():
    # the suggestion and the server's check use one guard, so a suggested label can always be saved
    names = [_sp("Ilse", "Aged Lord"), _sp("Gil", "Resting Soldier"), HERO]
    rows = [{"speakerName": "Resting Soldier"}, {"speakerName": "Ilse"}]
    labels = bible.speaker_labels(ENTS, names, rows, [], CFG)
    for sp, info in labels.items():
        label = info["locked"] or info["suggest"]
        if label is None:
            continue
        ents = bible.edit(ENTS, "char-01", label, "A courier.", sp)
        assert bible.problems(ents, names, rows, [], CFG) == [], sp


@pytest.mark.parametrize("hero", [HERO, HERO_BOX])
def test_problems_hold_a_protagonist_link_to_the_fallback_label(hero):
    names, sp = [hero], hero["speaker"]
    rows = [{"speakerName": sp}]
    ents = bible.edit(ENTS, "char-01", "the courier", "A courier.", sp)
    got = bible.problems(ents, names, rows, [], CFG)
    assert any("char-01" in p and "'the protagonist'" in p for p in got), got
    ok = bible.edit(ENTS, "char-01", "the protagonist", "A courier.", sp)
    # the fallback is no name and no scaffolding
    assert bible.problems(ok, names, rows, [], CFG) == []


def test_the_page_and_the_queue(client, data):
    draft(data / "ch1")
    q = client.get("/api/queue").json()
    assert {
        "scene": "ch1-s001",
        "panel": "bible",
        "stage": 5,
        "reason": "The story bible for ch1 is not confirmed yet.",
        "url": "/chapter/ch1/bible",
        "kind": "bible",
        "skipped": False,
        "editable": False,
        "key": ["bible", "ch1-s001", "/chapter/ch1/bible"],
    } in q
    page = client.get("/chapter/ch1/bible").text
    assert "the courier" in page and "char-01" in page
    _answer_all(client)
    r = client.post("/api/chapter/ch1/bible", json={"action": "confirm"})
    assert r.status_code == 200 and (data / "ch1" / "bible.json").is_file()
    assert all(i["panel"] != "bible" for i in client.get("/api/queue").json())


def test_bible_disabled_controls_name_their_reasons(client, data):
    # rule 3 (ADR 0091): Confirm, Previous, Split and the speaker select each name a reason; bible.js fills the
    # speaker note while the select is locked
    draft(data / "ch1")
    page = client.get("/chapter/ch1/bible").text
    first, last = _cards(page)
    assert "id=confirm class='btn p' disabled aria-describedby=confirm-why>" in last
    assert "<span class=why id=confirm-why>2 characters still to mark</span>" in last
    assert (
        "aria-describedby='card-char-01-prev-why'" in first
        and "id='card-char-01-split-why'" in first
    )
    assert "<select class=speaker aria-describedby='card-char-01-speaker-why'>" in page
    assert "<span class='dim speaker-note' id='card-char-01-speaker-why'></span>" in page


def test_the_progress_says_1_character_not_characters_s(client, data):
    draft(data / "ch1", ENTS[:1])
    page = client.get("/chapter/ch1/bible").text
    assert "(s)" not in page and "0 of 1 character done" in page
    assert "<span class=cpos> · 1 of 1</span>" in page
    draft(data / "ch1", ENTS[:2])
    assert "0 of 2 characters done" in client.get("/chapter/ch1/bible").text


def test_chapter_header_shows_the_bible_state(client, data):
    draft(data / "ch1")
    assert "Story bible: draft, not confirmed." in client.get("/chapter/ch1").text
    _answer_all(client)
    client.post("/api/chapter/ch1/bible", json={"action": "confirm"})
    assert "Story bible: confirmed." in client.get("/chapter/ch1").text


def test_edit_then_confirm_through_the_routes_keeps_the_edit(client, data):
    draft(data / "ch1")
    url = "/api/chapter/ch1/bible"
    r = client.post(
        url, json={"action": "edit", "id": "char-01", "label": "the courier", "full": "Edited."}
    )
    assert r.status_code == 200
    _answer_all(client)
    assert client.post(url, json={"action": "confirm"}).status_code == 200
    doc = json.loads((data / "ch1" / "bible.json").read_text(encoding="utf-8"))
    assert doc["entities"][0]["full"] == "Edited."
    assert "Edited." in client.get("/chapter/ch1/bible").text


@pytest.mark.parametrize(
    ("name", "text"), [(bible.DRAFT, "{not json"), (bible.CONFIRMED, "[1, 2]")]
)
def test_a_damaged_bible_file_skips_that_chapter_with_a_note_not_a_500(client, data, name, text):
    # final review M10: one hand-damaged file must not take the whole queue down
    draft(data / "ch1")
    (data / "ch1" / name).write_text(text, encoding="utf-8")
    r = client.get("/api/queue")
    assert r.status_code == 200
    (item,) = [i for i in r.json() if i["panel"] == "bible"]
    assert (item["stage"], item["kind"]) == (0, "problem")  # a note above the deck, not a card
    assert item["reason"].startswith(f"Can't read: {name} does not parse")
    assert client.get("/").status_code == 200


def test_an_entity_with_no_shots_is_a_warning_not_an_error(client, data):
    # final review M5: pass 2 slices the bible by appearances, so a card with none never reaches it
    none = {**ENTS[1], "appearances": []}
    draft(data / "ch1", [ENTS[0], none])
    warn = f"{none['id']} has no shots; pass 2 will never see it"
    page = client.get("/chapter/ch1/bible").text
    # the To do row (ADR 0083) names the card as the card does and links to it by its id, not by parsing the warning
    assert f"<a href='#c={none['id']}'><span>" in page
    assert f"{none['label']} has no shots: pass 2 will never see it" in page
    _answer_all(client)
    r = client.post("/api/chapter/ch1/bible", json={"action": "confirm"})
    assert r.status_code == 200 and r.json()["warnings"] == [warn]


def test_a_scene_id_in_a_text_is_scaffolding_as_the_worker_says(client, data):
    # final review M1: the worker's literals hold the chapter's scene ids; the review's now do too
    draft(data / "ch1")
    r = client.post("/api/chapter/ch1/bible", json={"action": "edit", "id": "char-01", "label": "the courier",
                                                    "full": "Seen in ch1-s002 by the gate."})  # fmt: skip
    assert r.status_code == 400 and "scaffolding" in r.json()["detail"]


def test_confirm_hashes_the_raw_draft_bytes(client, data):
    draft(data / "ch1")
    path = data / "ch1" / bible.DRAFT
    path.write_bytes(path.read_bytes() + b"\n\n")  # bytes json.dumps would never reproduce
    raw = path.read_bytes()
    _answer_all(client)
    assert client.post("/api/chapter/ch1/bible", json={"action": "confirm"}).status_code == 200
    doc = json.loads((data / "ch1" / "bible.json").read_text(encoding="utf-8"))
    assert doc["draft_sha256"] == hashlib.sha256(raw).hexdigest()
    # fleet_worker is not importable in the review test environment, so the worker's
    # bundle.load_chapter(need_bible=True) is not called here; the hash equality is the contract.


def test_a_split_never_reuses_an_id_across_requests(client, data):
    draft(data / "ch1")
    url = "/api/chapter/ch1/bible"
    assert (
        client.post(url, json={"action": "merge", "keep": "char-01", "drop": "char-02"}).status_code
        == 200
    )
    r = client.post(url, json={"action": "split", "id": "char-01", "scenes": ["ch1-s003"]})
    assert r.status_code == 200
    _answer_all(client)
    assert client.post(url, json={"action": "confirm"}).status_code == 200
    doc = json.loads((data / "ch1" / "bible.json").read_text(encoding="utf-8"))
    assert [e["id"] for e in doc["entities"]] == ["char-01", "char-03"]


def test_a_speaker_first_draft_names_skipped_speakers_and_their_blank_cards_block_confirm(
    client, data
):
    # the speaker-first worker skips a speaker, not a scene, and leaves a blank card for the reviewer to write
    blank = {
        **ENTS[0],
        "label": "",
        "full": "",
        "appearances": [],
        "seen": False,
        "speaker": "Wren",
    }
    draft(data / "ch1", entities=[blank, *ENTS[1:]], skipped=[{"scene": "ch1-s001", "entity": blank["id"],
          "reason": "invalid"}], method="speaker-first")  # fmt: skip
    page = client.get("/chapter/ch1/bible").text
    # the reviewer reads speakers by name on this local page (ids alone said nothing)
    assert f"1 speaker was not described by the model: Wren ({blank['id']}, invalid)" in page
    assert "not read" not in page and "ack-skipped" not in page
    # the intro explains the speaker-first review, not the hand-linking of names
    assert "Leave it at (none)" not in page and "Each card is one speaker from the script" in page
    url = "/api/chapter/ch1/bible"
    r = client.post(url, json={"action": "confirm"})
    assert (
        r.status_code == 400 and "skipped" not in r.text
    )  # refused by the empty texts, not the old ack
    assert not (data / "ch1" / "bible.json").exists()


def test_the_protagonist_label_is_not_refused_as_a_name_but_a_real_default_name_still_is():
    # ch1: the script's speaker id is "Protagonist" (box <HERO_NAME>); the label code requires, "the protagonist",
    # must not trip the name guard, or the card can never be saved
    cfg = {"bible_label_cap": 40, "bible_full_cap": 200, "script_run_words": 6}
    hero = {**ENTS[0], "label": "the protagonist", "speaker": "Protagonist"}
    names = [{"speaker": "Protagonist", "box": "<HERO_NAME>", "forms": []}]
    rows = [{"speakerName": "Protagonist", "text": "Hello."}]
    assert bible.problems([hero], names, rows, ["Hello."], cfg) == []
    # a default name that is a real name stays guarded everywhere
    named = [{"speaker": "Will", "box": "<HERO_NAME>", "forms": []}]
    other = {**ENTS[1], "label": "Will's sister"}
    msgs = bible.problems(
        [{**hero, "speaker": "Will"}, other], named, [{"speakerName": "Will"}], [], cfg
    )
    assert any("holds a name" in m for m in msgs)


def test_blank_cards_block_only_confirm_never_an_edit_of_another_card(client, data):
    # the maintainer could not add a shot while two skipped speakers' cards were still blank
    blanks = [{**ENTS[0], "id": f"char-0{n}", "label": "", "full": "", "appearances": [], "seen": False}
              for n in (5, 6)]  # fmt: skip
    draft(data / "ch1", entities=[*ENTS, *blanks], method="speaker-first",
          skipped=[{"scene": "ch1-s001", "entity": b["id"], "reason": "invalid"} for b in blanks])  # fmt: skip
    url = "/api/chapter/ch1/bible"
    r = client.post(url, json={"action": "edit", "id": "char-01", "label": "the tall courier",
                               "full": ENTS[0]["full"], "speaker": None})  # fmt: skip
    assert r.status_code == 200, r.text
    r = client.post(url, json={"action": "edit", "id": "char-05", "label": "the old soldier", "full": "",
                               "speaker": None})  # fmt: skip
    assert r.status_code == 200, r.text  # half-written is fine until confirm
    r = client.post(url, json={"action": "confirm"})
    assert r.status_code == 400 and "empty" in r.text
    assert not (data / "ch1" / "bible.json").exists()


def test_skipped_scenes_show_in_a_banner_and_confirm_needs_an_acknowledgement(client, data):
    draft(data / "ch1", skipped=[{"scene": "ch1-s001", "reason": "no_answer"}])
    page = client.get("/chapter/ch1/bible").text
    assert "1 scene was not read" in page and "ch1-s001 (no_answer)" in page
    url = "/api/chapter/ch1/bible"
    r = client.post(url, json={"action": "confirm"})
    assert r.status_code == 400 and not (data / "ch1" / "bible.json").exists()
    _answer_all(client)
    r = client.post(url, json={"action": "confirm", "ack_skipped": True})
    assert r.status_code == 200 and (data / "ch1" / "bible.json").is_file()


LAST = "Pass 2 still uses the bible you last confirmed until you confirm again."


def test_the_page_says_pass_2_uses_the_last_confirmed_bible_while_edits_are_pending(client, data):
    draft(data / "ch1")
    url = "/api/chapter/ch1/bible"
    assert LAST not in client.get("/chapter/ch1/bible").text  # never confirmed
    _answer_all(client)
    assert client.post(url, json={"action": "confirm"}).status_code == 200
    assert LAST not in client.get("/chapter/ch1/bible").text  # confirmed, nothing pending
    r = client.post(
        url, json={"action": "edit", "id": "char-01", "label": "the courier", "full": "Later."}
    )
    assert r.status_code == 200
    assert LAST in client.get("/chapter/ch1/bible").text  # edits pending over a confirmed bible
    assert client.post(url, json={"action": "confirm"}).status_code == 200
    assert LAST not in client.get("/chapter/ch1/bible").text


def test_bad_types_are_a_400_not_a_500(client, data):
    draft(data / "ch1")
    url = "/api/chapter/ch1/bible"
    edit = {"action": "edit", "id": "char-01", "label": "the courier", "full": "A courier."}
    assert client.post(url, json={**edit, "speaker": ["x"]}).status_code == 400
    assert client.post(url, json={**edit, "id": ["char-01"]}).status_code == 400
    assert client.post(url, json={**edit, "label": 5}).status_code == 400
    split = {"action": "split", "id": "char-02", "scenes": "ch1-s003"}
    assert client.post(url, json=split).status_code == 400
    assert client.post(url, json={**split, "scenes": [3]}).status_code == 400
    merge = {"action": "merge", "keep": "char-01", "drop": 2}
    assert client.post(url, json=merge).status_code == 400


def test_a_failed_bible_json_write_leaves_no_confirm_row(client, data, store, monkeypatch):
    draft(data / "ch1")

    def boom(*_):
        raise OSError("disk full")

    monkeypatch.setattr(bible, "confirm", boom)
    _answer_all(client)
    r = client.post("/api/chapter/ch1/bible", json={"action": "confirm"})
    assert r.status_code == 500
    assert [c for c in store.history("ch1") if c.target == bible.TARGET] == []


# ---- the review page's assembly (task 13g): "are these the same person?" and "who is this?" ----

SHOTS = {
    "ch1-s002": [
        {"shot": 1, "start": 10.0},
        {"shot": 2, "start": 15.0},
        {"shot": 3, "start": 20.25},
    ],
    "ch1-s003": [{"shot": 1, "start": 30.0}],
}


def test_an_entity_strip_has_every_shot_grouped_by_scene_in_chapter_order():
    ent = {**ENTS[0], "appearances": [{"scene": "ch1-s003", "shots": [1, 4]},
                                      {"scene": "ch1-s002", "shots": [2, 3]}]}  # fmt: skip
    got = bible.entity_strips([ent], ORDER, SHOTS, {"ch1-s002": 30.0, "ch1-s003": 50.0})
    # a shot plays from its start to the next shot's start; the scene's last shot to the scene's end
    assert got == {
        "char-01": [
            {"scene": "ch1-s002", "listen": "/scene/ch1-s002/listen", "frames": [
                {"shot": 2, "t": 15.0, "end": 20.25, "src": "/media/ch1-s002/frame?t=15.000"},
                {"shot": 3, "t": 20.25, "end": 30.0, "src": "/media/ch1-s002/frame?t=20.250"}]},
            {"scene": "ch1-s003", "listen": "/scene/ch1-s003/listen", "frames": [
                {"shot": 1, "t": 30.0, "end": 50.0, "src": "/media/ch1-s003/frame?t=30.000"},
                {"shot": 4, "t": None, "end": None, "src": None}]},  # a shot the manifest lacks: no frame, still listed
        ]
    }  # fmt: skip


def test_an_entity_in_a_scene_without_shots_keeps_its_group():
    ent = {**ENTS[0], "appearances": [{"scene": "ch1-s001", "shots": [1]}]}
    got = bible.entity_strips([ent], ORDER, {"ch1-s001": None}, {})
    assert got["char-01"][0]["frames"] == [{"shot": 1, "t": None, "end": None, "src": None}]


CARD_LINES = [  # lines.json: scene, event, order, start time
    {"scene": "ch1-s001", "event": "e1", "order": 1, "t": 1.0, "end": 2.0, "score": 1.0},
    {"scene": "ch1-s001", "event": "e1", "order": 2, "t": 3.0, "end": 4.0, "score": 1.0},
    {"scene": "ch1-s001", "event": "e1", "order": 3, "t": 5.0, "end": 6.0, "score": 1.0},
    {"scene": "ch1-s002", "event": "e2", "order": 1, "t": 12.0, "end": 13.0, "score": 1.0},
    {"scene": "ch1-s003", "event": "e3", "order": 1, "t": 31.5, "end": 33.0, "score": 1.0},
    {"scene": "ch1-s003", "event": "e3", "order": 2, "t": 34.0, "end": 35.0, "score": 1.0},
]
CARD_ROWS = [
    {"scene": "e1", "order": 1, "text": "First of Tam.", "speakerName": "Tam"},
    {"scene": "e1", "order": 2, "text": "Wren once.", "speakerName": "Wren"},
    {"scene": "e1", "order": 3, "text": "Second of Tam.", "speakerName": "Tam"},
    {"scene": "e2", "order": 1, "text": "Tam again.", "speakerName": "Tam"},
    {"scene": "e3", "order": 1, "text": "Tam last.", "speakerName": "Tam"},
    {
        "scene": "e3",
        "order": 2,
        "text": "<HERO_NAME> waits for <HERO_NAME>.",
        "speakerName": "<HERO_NAME>",
    },
]
CARD_NAMES = [
    {"speaker": "Tam", "box": "???", "forms": [], "shown_from": {"scene": "ch1-s002", "order": 1}},
    {"speaker": "Wren", "box": "Wren", "forms": [], "shown_from": None},
    {"speaker": "<HERO_NAME>", "box": "<HERO_NAME>", "forms": [], "shown_from": None},
    {"speaker": "Pell", "box": "Pell", "forms": [], "shown_from": None},  # no line in this chapter
]
CARD_SCENES = [("ch1-s001", "e1"), ("ch1-s002", "e2"), ("ch1-s003", "e3")]


def test_the_protagonist_reads_as_the_stand_in_wherever_the_token_is():
    # the namer writes him as {speaker: <default name>, box: "<HERO_NAME>"}: the page must not show the default name
    by_box = {"speaker": "Wren", "box": "<HERO_NAME>", "forms": ["<HERO_NAME>"], "shown_from": None}
    by_id = {"speaker": "<HERO_NAME>", "box": "<HERO_NAME>", "forms": [], "shown_from": None}
    fallback = bible.pass2rules.TOKEN_FALLBACKS["<HERO_NAME>"]
    assert bible.display_name(by_box) == bible.display_name(by_id) == fallback
    assert bible.display_name(CARD_NAMES[0]) == "Tam"
    names = [n if n["speaker"] != "Wren" else by_box for n in CARD_NAMES]
    got = {
        c["speaker"]: c["shown"]
        for c in bible.speaker_cards(CARD_SCENES, CARD_LINES, CARD_ROWS, names)
    }
    assert got["Wren"] == fallback


def test_speaker_cards_take_frames_at_line_starts_three_at_most_from_different_scenes_first():
    got = {
        c["speaker"]: c for c in bible.speaker_cards(CARD_SCENES, CARD_LINES, CARD_ROWS, CARD_NAMES)
    }
    assert list(got) == ["Tam", "Wren", "<HERO_NAME>"]  # names.json order; Pell has no line here
    tam = got["Tam"]["frames"]
    # four lines in three scenes: one per scene before a second from the same scene, shown in time order
    assert [(f["scene"], f["t"], f["text"]) for f in tam] == [
        ("ch1-s001", 1.0, "First of Tam."), ("ch1-s002", 12.0, "Tam again."), ("ch1-s003", 31.5, "Tam last.")]  # fmt: skip
    assert tam[0]["src"] == "/media/ch1-s001/frame?t=1.000"
    assert [f["end"] for f in tam] == [2.0, 13.0, 33.0]  # a clip plays to the line's end
    assert tam[0]["listen"] == "/scene/ch1-s001/listen"
    assert [f["box"] for f in tam] == [
        "???",
        "Tam",
        "Tam",
    ]  # what the box shows, as the room says it
    assert len(got["Wren"]["frames"]) == 1 and got["Wren"]["shown"] == "Wren"


def test_a_speaker_with_lines_in_one_scene_gets_frames_from_that_scene():
    lines = [x for x in CARD_LINES if x["scene"] == "ch1-s001"]
    got = bible.speaker_cards(CARD_SCENES, lines, CARD_ROWS, CARD_NAMES)
    tam = next(c for c in got if c["speaker"] == "Tam")
    assert [f["t"] for f in tam["frames"]] == [1.0, 5.0]


def test_the_hero_token_shows_as_its_stand_in_never_raw():
    got = bible.speaker_cards(CARD_SCENES, CARD_LINES, CARD_ROWS, CARD_NAMES)
    hero = next(c for c in got if c["speaker"] == "<HERO_NAME>")
    assert hero["shown"] == "the protagonist"
    assert hero["frames"][0]["text"] == "the protagonist waits for the protagonist."
    assert hero["frames"][0]["box"] == "The protagonist"
    assert "<HERO_NAME>" not in json.dumps(
        [{k: v for k, v in c.items() if k != "speaker"} for c in got]
    )


def test_no_script_table_or_no_lines_gives_no_speaker_cards():
    assert bible.speaker_cards(CARD_SCENES, CARD_LINES, None, CARD_NAMES) is None
    assert bible.speaker_cards(CARD_SCENES, None, CARD_ROWS, CARD_NAMES) == []
    assert bible.speaker_cards(CARD_SCENES, CARD_LINES, CARD_ROWS, None) == []


def test_the_page_shows_every_shot_lazily_and_says_when_the_table_is_missing(tableless, data):
    from test_listen import manifest

    client = tableless

    ent = {**ENTS[0], "appearances": [{"scene": "ch1-s002", "shots": [1, 2]}]}
    draft(data / "ch1", [ent, ENTS[1]])
    (data / "ch1-s002").mkdir()
    (data / "ch1-s002" / "manifest.tsv").write_text(
        manifest((10.0, 5.0), (15.0, 5.0)), encoding="utf-8"
    )
    page = client.get("/chapter/ch1/bible").text
    # the card's one frames grid (ADR 0083) is drawn by bible.js, lazily, from the embedded frames
    got = [(f["src"], f["picked"]) for f in _embedded(page)["char-01"]["frames"]]
    assert got == [("/media/ch1-s002/frame?t=10.000", True),
                   ("/media/ch1-s002/frame?t=15.000", True)]  # fmt: skip
    assert "No script table" in page  # the speakers section says so; the entity cards still render
    assert "data-id='char-02'" in page
    assert client.get("/static/bible.js").status_code == 200  # the page's scripts are served
    assert client.get("/static/bible-plan.js").status_code == 200


def test_the_page_shows_speaker_cards_from_the_rooms_table_and_names(make_client, room):  # noqa: F811
    draft(room / "ch1")
    page = make_client().get("/chapter/ch1/bible").text
    # test_listen's room: Tam speaks at 2.0 s (ch1-s001) and 12.0 s (ch1-s002), Wren at 6.0 s and 21.0 s
    assert "data-speaker='Tam'" in page and "data-speaker='Wren'" in page
    assert (
        "src='/media/ch1-s001/frame?t=2.000'" in page
        and "src='/media/ch1-s002/frame?t=12.000'" in page
    )
    assert "The tide is turning early." in page
    assert "No script table" not in page
    assert (
        "preload=none" in page and "autoplay" not in page
    )  # nothing plays or loads before a click


def test_a_linked_card_is_titled_by_who_it_is(make_client, room):  # noqa: F811
    draft(room / "ch1")
    c = make_client()
    r = c.post("/api/chapter/ch1/bible",
               json={"action": "edit", "id": "char-01", "label": "the courier", "full": "A courier.", "speaker": "Tam"})  # fmt: skip
    assert r.status_code == 200, r.text
    page = c.get("/chapter/ch1/bible").text
    first, second = _cards(page)
    # linked: the name; the label kept for unlinking (data-label)
    assert "data-label='the courier'" in first and "<span class=cname>Tam</span>" in first
    assert (
        "data-label='the woman in red'" in second
        and "<span class=cname>the woman in red</span>" in second
    )


def test_the_page_embeds_each_speakers_label_rule_and_each_draft_label(make_client, room):  # noqa: F811
    import html
    import re

    draft(room / "ch1")
    c = make_client()
    r = c.post("/api/chapter/ch1/bible",
               json={"action": "edit", "id": "char-01", "label": "the rider", "full": "A courier.", "speaker": None})  # fmt: skip
    assert r.status_code == 200, r.text
    page = c.get("/chapter/ch1/bible").text
    labels = json.loads(html.unescape(re.search(r"data-labels='([^']*)'", page).group(1)))
    # test_listen's names: Tam's box is a role (Lamplighter), Wren's is ???
    assert labels == {"Tam": {"suggest": "the lamplighter", "locked": None},
                      "Wren": {"suggest": None, "locked": None}}  # fmt: skip
    meta = json.loads(html.unescape(re.search(r"data-entities='([^']*)'", page).group(1)))
    drafts = {m["id"]: m["draft"] for m in meta}
    assert drafts == {"char-01": "the courier", "char-02": "the woman in red"}


def test_no_draft_is_a_404_page_and_route(client, data):
    assert client.get("/chapter/ch1/bible").status_code == 404
    assert client.post("/api/chapter/ch1/bible", json={"action": "confirm"}).status_code == 404


SF = [{"id": "char-01", "kind": "character", "label": "a", "full": "f", "speaker": "Ilse",
       "first": {"scene": "ch1-s002", "shot": 2}, "appearances": [{"scene": "ch1-s002", "shots": [2]}],
       "candidates": [{"scene": "ch1-s002", "shot": 2, "line": "e:1"}, {"scene": "ch1-s003", "shot": 5, "line": "e:2"}],
       "seen": True},
      {"id": "char-02", "kind": "character", "label": "b", "full": "f", "speaker": "Bram",
       "first": {"scene": "ch1-s003", "shot": 1}, "appearances": [{"scene": "ch1-s003", "shots": [1]}],
       "candidates": [], "seen": True}]  # fmt: skip
CFG3 = {"bible_label_cap": 40, "bible_full_cap": 200, "script_run_words": 6}


def test_set_shot_adds_and_removes_and_keeps_scene_order():
    on = bible.set_shot(SF, "char-01", "ch1-s003", 5, True, ORDER)[0]
    assert on["appearances"] == [
        {"scene": "ch1-s002", "shots": [2]},
        {"scene": "ch1-s003", "shots": [5]},
    ]
    assert on["seen"]
    off = bible.set_shot(SF, "char-01", "ch1-s002", 2, False, ORDER)[0]
    assert off["appearances"] == [] and off["seen"] is False
    assert off["first"] == {"scene": "ch1-s002", "shot": 2}


def test_an_entity_with_no_candidates_may_add_any_known_shot_of_the_scene():
    # a split-off half (candidates []) is a different person: it may pick any real shot, never an unknown one
    on = bible.set_shot(SF, "char-02", "ch1-s003", 3, True, ORDER, {"ch1-s003": {1, 3}})[1]
    assert on["appearances"] == [{"scene": "ch1-s003", "shots": [1, 3]}]
    with pytest.raises(ValueError, match="not a shot of the scene"):
        bible.set_shot(SF, "char-02", "ch1-s003", 9, True, ORDER, {"ch1-s003": {1, 3}})


def test_merging_two_speakers_keeps_both_links():
    (m,) = bible.merge(SF, "char-01", "char-02", ORDER)
    assert m["speaker"] == "Ilse" and m["also_speakers"] == ["Bram"]


def test_one_speaker_in_two_entities_is_still_refused_counting_also_speakers():
    two = [{**SF[0], "also_speakers": ["Bram"]}, SF[1]]
    names = [
        {"speaker": "Ilse", "box": "?", "forms": []},
        {"speaker": "Bram", "box": "?", "forms": []},
    ]
    assert any("same name" in m for m in bible.problems(two, names, [], [], CFG3))


def test_candidate_frames_carry_a_frame_when_the_shot_is_known_and_none_otherwise():
    shots = {"ch1-s002": [{"shot": 3, "start": 6.0}, {"shot": 2, "start": 3.5}]}
    got = bible.candidate_frames(SF, shots)
    assert got["char-01"] == [  # end = the next shot's start, so the lightbox plays only this shot
        {"scene": "ch1-s002", "shot": 2, "line": "e:1", "t": 3.5, "end": 6.0, "src": "/media/ch1-s002/frame?t=3.500"},
        {"scene": "ch1-s003", "shot": 5, "line": "e:2", "t": None, "end": None, "src": None},
    ]  # fmt: skip
    assert got["char-02"] == []


def test_a_place_me_candidates_frame_is_at_its_own_time_the_one_the_worker_crops():
    # final review I1: the click is made on the frame fleet-pass2 bible --placed crops, not at the shot's start
    shots = {"ch1-s002": [{"shot": 3, "start": 6.0}, {"shot": 2, "start": 3.5}]}
    card = {**SF[0], "needs_place": True,
            "candidates": [{"scene": "ch1-s002", "shot": 2, "line": "e:1", "t": 4.75}]}  # fmt: skip
    (got,) = bible.candidate_frames([card], shots)["char-01"]
    assert got["t"] == 4.75 and got["src"] == "/media/ch1-s002/frame?t=4.750"
    assert got["end"] == 6.0


def _sf_draft(folder):
    draft(
        folder, [{**SF[0], "speaker": "Tam"}, {**SF[1], "speaker": "Wren"}]
    )  # the room's names.json
    p = folder / bible.DRAFT
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["method"] = "speaker-first"
    p.write_text(json.dumps(doc), encoding="utf-8")


def test_a_speaker_first_draft_refuses_a_changed_speaker_link_but_takes_a_shot(
    make_client,  # noqa: F811
    room,  # noqa: F811
):
    _sf_draft(room / "ch1")
    c = make_client()
    url = "/api/chapter/ch1/bible"
    base = {"action": "edit", "id": "char-01", "label": "a", "full": "f"}
    r = c.post(url, json={**base, "speaker": "Wren"})
    assert r.status_code == 400 and "set from the script" in r.text
    assert c.post(url, json={**base, "speaker": "Tam"}).status_code == 200
    r = c.post(
        url, json={"action": "shot", "id": "char-01", "scene": "ch1-s003", "shot": 5, "on": True}
    )
    assert r.status_code == 200, r.text
    page = c.get("/chapter/ch1/bible").text
    assert "data-method='speaker-first'" in page and "Name in the script" in page


def test_an_old_draft_keeps_an_editable_speaker_select(make_client, room):  # noqa: F811
    draft(room / "ch1")
    page = make_client().get("/chapter/ch1/bible").text
    assert "set from the script" not in page and "data-method=''" in page


def _sf_two_scene(folder, speakers=("Tam", "Wren")):
    ents = [{**SF[0], "speaker": speakers[0],
             "appearances": [{"scene": "ch1-s002", "shots": [2]}, {"scene": "ch1-s003", "shots": [5]}]},
            {**SF[1], "speaker": speakers[1]}]  # fmt: skip
    draft(folder, ents)
    p = folder / bible.DRAFT
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["method"] = "speaker-first"
    p.write_text(json.dumps(doc), encoding="utf-8")


def test_a_split_new_entity_has_no_speaker_links_or_candidates():
    ents = [{**SF[0], "also_speakers": ["Bram"],
             "appearances": [{"scene": "ch1-s002", "shots": [2]}, {"scene": "ch1-s003", "shots": [5]}]}]  # fmt: skip
    a, b = bible.split(ents, "char-01", ["ch1-s003"], ORDER)
    assert a["speaker"] == "Ilse" and a["also_speakers"] == ["Bram"] and len(a["candidates"]) == 2
    assert b["speaker"] is None and "also_speakers" not in b and b["candidates"] == []
    assert b["seen"] is True


def test_split_then_confirm_of_a_speaker_first_entity_is_accepted(make_client, room):  # noqa: F811
    _sf_two_scene(room / "ch1")
    c = make_client()
    url = "/api/chapter/ch1/bible"
    assert (
        c.post(url, json={"action": "split", "id": "char-01", "scenes": ["ch1-s003"]}).status_code
        == 200
    )
    _answer_all(c)
    assert c.post(url, json={"action": "confirm"}).status_code == 200


def test_an_unlinked_entity_may_be_linked_on_a_speaker_first_draft(make_client, room):  # noqa: F811
    _sf_two_scene(room / "ch1", speakers=(None, "Wren"))
    c = make_client()
    base = {"action": "edit", "id": "char-01", "label": "a", "full": "f"}
    assert c.post("/api/chapter/ch1/bible", json={**base, "speaker": "Tam"}).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"scene": "nope", "shot": 5, "on": True},
        {"scene": "ch1-s003", "shot": 9, "on": True},  # not a candidate
        {"scene": "ch1-s003", "shot": "5", "on": True},
    ],
)
def test_a_bad_shot_action_is_a_400_and_records_nothing(make_client, room, body):  # noqa: F811
    _sf_two_scene(room / "ch1")
    c = make_client()
    r = c.post("/api/chapter/ch1/bible", json={"action": "shot", "id": "char-01", **body})
    assert r.status_code == 400, r.text


def test_a_shot_of_an_entity_without_candidates_must_exist_in_the_scene(make_client, room):  # noqa: F811
    draft(room / "ch1")  # an old draft: no candidates
    c = make_client()
    r = c.post("/api/chapter/ch1/bible",
               json={"action": "shot", "id": "char-01", "scene": "ch1-s002", "shot": 999, "on": True})  # fmt: skip
    assert r.status_code == 400


def test_a_shot_action_records_the_new_appearances(make_client, room, store):  # noqa: F811
    _sf_two_scene(room / "ch1")
    c = make_client()
    r = c.post("/api/chapter/ch1/bible",
               json={"action": "shot", "id": "char-01", "scene": "ch1-s003", "shot": 5, "on": False})  # fmt: skip
    assert r.status_code == 200, r.text
    row = store.effective("ch1", bible.TARGET)
    assert row.value[0]["appearances"] == [{"scene": "ch1-s002", "shots": [2]}]


def test_merge_takes_the_other_speaker_when_the_kept_one_has_none_and_unions_candidates():
    a = {**SF[0], "speaker": None, "seen": False, "candidates": [SF[0]["candidates"][1]]}
    b = {**SF[1], "candidates": SF[0]["candidates"], "seen": True}
    (m,) = bible.merge([a, b], "char-01", "char-02", ORDER)
    assert m["speaker"] == "Bram" and "also_speakers" not in m
    assert [(c["scene"], c["shot"]) for c in m["candidates"]] == [("ch1-s003", 5), ("ch1-s002", 2)]
    assert m["seen"] is True


def test_an_also_speaker_outside_names_json_is_flagged():
    two = [{**SF[0], "also_speakers": ["Nobody"]}, SF[1]]
    names = [
        {"speaker": "Ilse", "box": "?", "forms": []},
        {"speaker": "Bram", "box": "?", "forms": []},
    ]
    assert any(
        "char-01" in m and "names.json" in m for m in bible.problems(two, names, [], [], CFG3)
    )


def test_removing_a_shot_that_is_not_picked_is_a_400_and_records_nothing(make_client, room, store):  # noqa: F811
    _sf_two_scene(room / "ch1")
    c = make_client()
    url = "/api/chapter/ch1/bible"
    off = {"action": "shot", "id": "char-01", "scene": "ch1-s003", "shot": 5, "on": False}
    assert c.post(url, json=off).status_code == 200
    n = len(store.history("ch1"))
    r = c.post(url, json=off)  # now unpicked
    assert r.status_code == 400 and "not picked" in r.text
    assert len(store.history("ch1")) == n


# --- ADR 0080: the reviewer places the speakers code could not locate ---

PLACE_ME = {**SF[1], "speaker": "Wren", "label": "", "full": "", "needs_place": True, "seen": True,
            "first": {"scene": "ch1-s002", "shot": 2},
            "appearances": [{"scene": "ch1-s002", "shots": [2]}, {"scene": "ch1-s003", "shots": [5]}],
            "candidates": [{"scene": "ch1-s002", "shot": 2, "line": "e:3"}, {"scene": "ch1-s003", "shot": 5, "line": "e:4"}]}  # fmt: skip
CLICK = {"action": "place", "id": "char-02", "scene": "ch1-s003", "shot": 5, "x": 0.8, "y": 0.25}
URL = "/api/chapter/ch1/bible"


def _place_draft(folder):
    draft(folder, [{**SF[0], "speaker": "Tam"}, PLACE_ME])
    p = folder / bible.DRAFT
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["method"] = "speaker-first"
    p.write_text(json.dumps(doc), encoding="utf-8")
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _embedded(page):
    import html
    import re

    return {
        e["id"]: e
        for e in json.loads(html.unescape(re.search(r"data-entities='([^']*)'", page).group(1)))
    }


def test_a_click_is_a_place_correction_mirrored_to_bible_places_json(make_client, room, store):  # noqa: F811
    sha = _place_draft(room / "ch1")
    r = make_client().post(URL, json=CLICK)
    assert r.status_code == 200, r.text
    row = store.effective("ch1", bible.PLACE)
    assert row.kind == "set" and row.based_on == sha
    assert row.value == {k: CLICK[k] for k in ("id", "scene", "shot", "x", "y")}
    mirror = json.loads((room / "ch1" / bible.PLACES).read_text(encoding="utf-8"))
    assert mirror == {"schema": "bible-places-v1", "chapter": "ch1", "draft_sha256": sha,
                      "places": {"char-02": {"scene": "ch1-s003", "shot": 5, "x": 0.8, "y": 0.25}}}  # fmt: skip
    assert (room / "ch1" / bible.DRAFT).read_bytes() and hashlib.sha256(
        (room / "ch1" / bible.DRAFT).read_bytes()
    ).hexdigest() == sha


def test_the_latest_click_per_entity_wins_one_row_per_click(make_client, room, store):  # noqa: F811
    _place_draft(room / "ch1")
    c = make_client()
    c.post(URL, json=CLICK)
    c.post(URL, json={**CLICK, "scene": "ch1-s002", "shot": 2, "x": 0.1, "y": 0.9})
    assert len([x for x in store.history("ch1") if x.target == bible.PLACE]) == 2
    mirror = json.loads((room / "ch1" / bible.PLACES).read_text(encoding="utf-8"))
    assert mirror["places"] == {"char-02": {"scene": "ch1-s002", "shot": 2, "x": 0.1, "y": 0.9}}


@pytest.mark.parametrize(
    "change",
    [
        {"id": "char-09"},  # no such entity
        {"id": "char-01"},  # code located it: nothing to place
        {"scene": "ch1-s003", "shot": 4},  # not one of its candidate shots
        {"x": 1.5},
        {"y": -0.1},
        {"x": True},  # a bool is not a number
        {"x": "0.5"},
    ],
)
def test_a_click_that_cannot_be_one_is_a_400_and_records_nothing(make_client, room, store, change):  # noqa: F811
    _place_draft(room / "ch1")
    r = make_client().post(URL, json={**CLICK, **change})
    assert r.status_code == 400
    assert store.history("ch1") == [] and not (room / "ch1" / bible.PLACES).exists()


def test_a_click_with_a_missing_field_is_a_400(make_client, room):  # noqa: F811
    _place_draft(room / "ch1")
    body = {k: v for k, v in CLICK.items() if k != "y"}
    assert make_client().post(URL, json=body).status_code == 400


def test_reverting_a_click_updates_the_mirror(make_client, room, store):  # noqa: F811
    _place_draft(room / "ch1")
    c = make_client()
    first = c.post(URL, json=CLICK).json()["recorded"][0]
    c.post(URL, json={**CLICK, "x": 0.2})
    second = store.effective("ch1", bible.PLACE).id
    assert c.post(f"/api/correction/{second}/revert").status_code == 200
    mirror = json.loads((room / "ch1" / bible.PLACES).read_text(encoding="utf-8"))
    assert mirror["places"]["char-02"]["x"] == 0.8  # back to the first click
    assert c.post(f"/api/correction/{first}/revert").status_code == 200
    assert json.loads((room / "ch1" / bible.PLACES).read_text(encoding="utf-8"))["places"] == {}


def test_undoing_a_reverted_click_mirrors_it_again(make_client, room, store):  # noqa: F811
    _place_draft(room / "ch1")
    c = make_client()
    c.post(URL, json=CLICK)
    click = store.effective("ch1", bible.PLACE).id
    rid = c.post(f"/api/correction/{click}/revert").json()["recorded"][0]
    assert json.loads((room / "ch1" / bible.PLACES).read_text(encoding="utf-8"))["places"] == {}
    assert c.post(f"/api/correction/{rid}/undo").status_code == 200
    mirror = json.loads((room / "ch1" / bible.PLACES).read_text(encoding="utf-8"))
    assert mirror["places"]["char-02"]["x"] == CLICK["x"]


def test_a_described_card_is_an_ordinary_card_and_is_not_placeable_again(make_client, room):  # noqa: F811
    _place_draft(room / "ch1")
    c = make_client()
    r = c.post(URL, json={"action": "edit", "id": "char-02", "label": "the tall guard", "full": "A tall guard.",
                          "speaker": "Wren"})  # fmt: skip
    assert r.status_code == 200, r.text
    assert _embedded(c.get("/chapter/ch1/bible").text)["char-02"]["needs_place"] is False
    assert c.post(URL, json=CLICK).status_code == 400
    # half a description keeps the card waiting to be placed
    assert bible.edit([PLACE_ME], "char-02", "a label", "", "Wren")[0]["needs_place"] is True


def test_the_page_carries_the_click_and_the_placed_description_of_this_draft(make_client, room):  # noqa: F811
    sha = _place_draft(room / "ch1")
    c = make_client()
    c.post(URL, json=CLICK)
    placed = {"schema": "bible-placed-v1", "chapter": "ch1", "draft_sha256": sha, "model": "m:1",
              "prompt_version": "bible-sf6", "entities": {"char-02": {"scene": "ch1-s003", "shot": 5, "x": 0.8, "y": 0.25,
              "box": [0.65, 0.0, 0.95, 0.7], "label": "the tall guard", "full": "A tall guard in grey mail."}}}  # fmt: skip
    (room / "ch1" / bible.PLACED).write_text(json.dumps(placed), encoding="utf-8")
    page = c.get("/chapter/ch1/bible").text
    e = _embedded(page)["char-02"]
    assert e["needs_place"] is True and e["place"] == {
        "scene": "ch1-s003",
        "shot": 5,
        "x": 0.8,
        "y": 0.25,
    }
    assert e["placed"] == {
        "label": "the tall guard",
        "full": "A tall guard in grey mail.",
        "scene": "ch1-s003",
        "shot": 5,
        "x": 0.8,
        "y": 0.25,
    }
    assert _embedded(page)["char-01"]["needs_place"] is False and "another draft" not in page
    assert "click the speaker" in page and "placed again" not in page


@pytest.mark.parametrize(
    "body",
    [
        {"action": "confirm"},
        {
            "action": "edit",
            "id": "char-01",
            "label": "the courier",
            "full": "A courier.",
            "speaker": "Tam",
        },
    ],
)
def test_without_the_script_table_the_checks_and_confirm_are_refused(
    make_client,  # noqa: F811
    room,  # noqa: F811
    store,
    body,
):
    # final review I4: the script-run and table-name checks need the table, as the listening room says
    _place_draft(room / "ch1")
    r = make_client(table=False).post(URL, json=body)
    assert r.status_code == 400 and r.json()["detail"] == pass2rules.NO_SCRIPT
    assert store.history("ch1") == [] and not (room / "ch1" / bible.CONFIRMED).exists()


def test_a_click_on_a_candidate_a_merge_brought_in_is_refused(make_client, room, store):  # noqa: F811
    # final review M4: --placed checks the draft card's candidates, so the page must too
    other = {**PLACE_ME, "id": "char-03", "speaker": None, "first": {"scene": "ch1-s003", "shot": 4},
             "appearances": [{"scene": "ch1-s003", "shots": [4]}],
             "candidates": [{"scene": "ch1-s003", "shot": 4, "line": "e:5"}]}  # fmt: skip
    draft(room / "ch1", [{**SF[0], "speaker": "Tam"}, PLACE_ME, other], method="speaker-first")
    c = make_client()
    r = c.post(URL, json={"action": "merge", "keep": "char-02", "drop": "char-03"})
    assert r.status_code == 200, r.text
    r = c.post(URL, json={**CLICK, "scene": "ch1-s003", "shot": 4})
    assert r.status_code == 400 and "candidate" in r.json()["detail"]
    assert c.post(URL, json=CLICK).status_code == 200  # its own draft candidate still takes a click


def test_two_saves_at_once_both_keep_their_change(make_client, room, store, monkeypatch):  # noqa: F811
    # final review M9: each save reads the state inside the lock, so the second starts from the first's result
    import threading
    import time

    draft(
        room / "ch1",
        [{**SF[0], "speaker": "Tam"}, {**SF[1], "speaker": "Wren"}],
        method="speaker-first",
    )
    real = bible.bible_state

    def slow(*a, **k):
        got = real(*a, **k)
        time.sleep(
            0.3
        )  # both requests read before either stores, unless the read is under the lock
        return got

    monkeypatch.setattr(bible, "bible_state", slow)
    c = make_client()
    edits = [{"action": "edit", "id": i, "label": f"the guard {n}", "full": "A guard.", "speaker": s}
             for n, (i, s) in enumerate((("char-01", "Tam"), ("char-02", "Wren")), 1)]  # fmt: skip
    codes = []
    threads = [
        threading.Thread(target=lambda b=b: codes.append(c.post(URL, json=b).status_code))
        for b in edits
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes == [200, 200]
    final = store.effective("ch1", bible.TARGET).value
    assert [e["label"] for e in final] == ["the guard 1", "the guard 2"]


def test_a_click_needs_no_script_table(make_client, room):  # noqa: F811
    _place_draft(room / "ch1")
    assert make_client(table=False).post(URL, json=CLICK).status_code == 200


def _placed_file(room, sha, **at):  # noqa: F811
    one = {"scene": "ch1-s003", "shot": 5, "x": 0.8, "y": 0.25, **at}
    placed = {"schema": "bible-placed-v1", "chapter": "ch1", "draft_sha256": sha, "model": "m:1",
              "prompt_version": "bible-sf6", "entities": {"char-02": {**one, "box": [0.65, 0.0, 0.95, 0.7],
              "label": "the tall guard", "full": "A tall guard in grey mail."}}}  # fmt: skip
    (room / "ch1" / bible.PLACED).write_text(json.dumps(placed), encoding="utf-8")


@pytest.mark.parametrize(
    "second",
    [
        {"x": 0.2},  # the same shot, another person
        {"y": 0.9},
        {"scene": "ch1-s002", "shot": 2},  # another candidate shot
    ],
)
def test_a_new_click_retires_the_old_placed_description(make_client, room, second):  # noqa: F811
    # final review I2: a description made for an earlier click is never offered for a later one
    sha = _place_draft(room / "ch1")
    c = make_client()
    c.post(URL, json=CLICK)
    _placed_file(room, sha)
    c.post(URL, json={**CLICK, **second})
    page = c.get("/chapter/ch1/bible").text
    assert _embedded(page)["char-02"]["placed"] is None
    assert "placed again: run fleet-pass2 bible --placed" in page


def test_a_reverted_click_does_not_keep_its_description(make_client, room, store):  # noqa: F811
    sha = _place_draft(room / "ch1")
    c = make_client()
    c.post(URL, json=CLICK)
    _placed_file(room, sha)
    c.post(f"/api/correction/{store.effective('ch1', bible.PLACE).id}/revert")
    page = c.get("/chapter/ch1/bible").text
    assert _embedded(page)["char-02"]["placed"] is None


def test_a_click_within_a_millionth_still_matches(make_client, room):  # noqa: F811
    sha = _place_draft(room / "ch1")
    c = make_client()
    c.post(URL, json=CLICK)
    _placed_file(room, sha, x=0.8 + 5e-7)
    page = c.get("/chapter/ch1/bible").text
    assert _embedded(page)["char-02"]["placed"]["label"] == "the tall guard"
    assert "placed again" not in page


def test_a_placed_file_for_another_draft_is_ignored_with_a_note(make_client, room):  # noqa: F811
    _place_draft(room / "ch1")
    (room / "ch1" / bible.PLACED).write_text(json.dumps(
        {"draft_sha256": "0" * 64, "entities": {"char-02": {"scene": "ch1-s003", "shot": 5, "label": "x", "full": "y"}}}),
        encoding="utf-8")  # fmt: skip
    page = make_client().get("/chapter/ch1/bible").text
    assert _embedded(page)["char-02"]["placed"] is None and "another draft" in page


def test_a_broken_placed_file_is_no_description_not_a_500(make_client, room):  # noqa: F811
    _place_draft(room / "ch1")
    (room / "ch1" / bible.PLACED).write_text("{not json", encoding="utf-8")
    r = make_client().get("/chapter/ch1/bible")
    assert r.status_code == 200 and _embedded(r.text)["char-02"]["placed"] is None


# --- ADR 0080 fix round: a click belongs to the draft it was made on, and to a card that still needs placing ---

EDIT_WREN = {
    "action": "edit",
    "id": "char-02",
    "label": "the tall guard",
    "full": "A tall guard.",
    "speaker": "Wren",
}


def _mirror(root):
    return json.loads((root / "ch1" / bible.PLACES).read_text(encoding="utf-8"))


def _new_draft(folder):
    """The draft run again: the same entities, different bytes (so another sha)."""
    p = folder / bible.DRAFT
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["model_digest"] = "another-run"
    p.write_text(json.dumps(doc), encoding="utf-8")
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_an_older_drafts_click_is_no_place_on_page_or_mirror(make_client, room, store):  # noqa: F811
    _place_draft(room / "ch1")
    c = make_client()
    c.post(URL, json=CLICK)
    new = _new_draft(room / "ch1")
    assert bible.current_places(store, "ch1", new, [PLACE_ME]) == {}
    assert _embedded(c.get("/chapter/ch1/bible").text)["char-02"]["place"] is None
    # the next write on the new draft rewrites the mirror: the old click is not in it
    assert (
        c.post(
            URL,
            json={"action": "edit", "id": "char-01", "label": "a", "full": "f2", "speaker": "Tam"},
        ).status_code
        == 200
    )
    assert _mirror(room) == {
        "schema": "bible-places-v1",
        "chapter": "ch1",
        "draft_sha256": new,
        "places": {},
    }


def test_reverting_a_click_from_an_older_draft_leaves_the_mirror_alone(make_client, room):  # noqa: F811
    _place_draft(room / "ch1")
    c = make_client()
    click = c.post(URL, json=CLICK).json()["recorded"][0]
    _new_draft(room / "ch1")
    before = (room / "ch1" / bible.PLACES).read_bytes()
    assert c.post(f"/api/correction/{click}/revert").status_code == 200
    assert (room / "ch1" / bible.PLACES).read_bytes() == before


def test_the_history_page_shows_each_placed_entitys_live_click_in_effect(make_client, room):  # noqa: F811
    draft(room / "ch1", [{**SF[0], "speaker": "Tam"}, PLACE_ME, {**PLACE_ME, "id": "char-03"}])
    c = make_client()
    one = c.post(URL, json=CLICK).json()["recorded"][0]
    two = c.post(URL, json={**CLICK, "id": "char-03"}).json()["recorded"][0]
    page = c.get("/history/ch1").text
    assert page.count("in effect") == 2
    assert f"data-revert='{one}'" in page and f"data-revert='{two}'" in page
    third = c.post(URL, json={**CLICK, "x": 0.3}).json()["recorded"][
        0
    ]  # supersedes the first, not the second
    page = c.get("/history/ch1").text
    assert page.count("in effect") == 2
    assert (
        f"data-revert='{one}'" not in page
        and f"data-revert='{third}'" in page
        and f"data-revert='{two}'" in page
    )


def test_two_clicks_hold_one_lock_and_both_reach_the_mirror(make_client, room, monkeypatch):  # noqa: F811
    from fleet_review import app as app_mod

    draft(room / "ch1", [{**SF[0], "speaker": "Tam"}, PLACE_ME, {**PLACE_ME, "id": "char-03"}])
    held = []
    real = bible.mirror_places

    def watch(*a, **k):
        held.append(app_mod.PLACES_LOCK.locked())
        return real(*a, **k)

    monkeypatch.setattr(bible, "mirror_places", watch)
    c = make_client()
    c.post(URL, json=CLICK)
    c.post(URL, json={**CLICK, "id": "char-03", "x": 0.4})
    assert set(_mirror(room)["places"]) == {"char-02", "char-03"} and held == [True, True]


def test_a_card_filled_by_an_edit_drops_out_of_the_mirror_and_the_page(make_client, room, store):  # noqa: F811
    _place_draft(room / "ch1")
    c = make_client()
    c.post(URL, json=CLICK)
    assert "char-02" in _mirror(room)["places"]
    assert c.post(URL, json=EDIT_WREN).status_code == 200
    assert _mirror(room)["places"] == {}
    assert _embedded(c.get("/chapter/ch1/bible").text)["char-02"]["place"] is None


def test_a_confirmed_role_can_be_suggested_as_a_label():
    soldier = {
        **_sp("Resting Soldier", "Resting Soldier"),
        "shown_from": {"scene": "d1-s001", "order": 0},
    }
    names = [_sp("Gil", "Resting Soldier"), soldier]
    rows = [{"speakerName": "Resting Soldier"}]
    assert (
        bible.speaker_labels(ENTS, names, rows, [], CFG)["Gil"]["suggest"] is None
    )  # guarded today
    got = bible.speaker_labels(ENTS, names, rows, [], CFG, roles=["Resting Soldier"])
    assert got["Gil"]["suggest"] == "the resting soldier"


def test_problems_leave_a_role_out_of_the_name_guard():
    soldier = {
        **_sp("Resting Soldier", "Resting Soldier"),
        "shown_from": {"scene": "d1-s001", "order": 0},
    }
    names, rows = [soldier], [{"speakerName": "Resting Soldier"}]
    ents = bible.edit(ENTS, "char-01", "the resting soldier", "A courier.", None)
    assert bible.problems(ents, names, rows, [], CFG) != []  # the guard holds the name today
    assert bible.problems(ents, names, rows, [], CFG, roles=["Resting Soldier"]) == []


def test_the_bible_routes_pass_the_roles_to_the_label_rules_and_the_checks(make_client, room):  # noqa: F811
    import html
    import re

    draft(room / "ch1")
    wren = next(
        s for s in listen_names(room)["speakers"] if s["speaker"] == "Wren"
    )  # shown from ch1-s001
    names_path = room / "ch1" / "names.json"

    def write(roles):
        doc = {
            "chapter": "ch1",
            "speakers": [{**wren, "box": "???"}, {**wren, "speaker": "Tam", "box": "Wren"}],
        }
        names_path.write_text(
            json.dumps({**doc, **({"roles": roles} if roles else {})}), encoding="utf-8"
        )

    def labels(c):
        page = c.get("/chapter/ch1/bible").text
        return json.loads(html.unescape(re.search(r"data-labels='([^']*)'", page).group(1)))

    edit = {
        "action": "edit",
        "id": "char-01",
        "label": "the wren",
        "full": "A courier.",
        "speaker": None,
    }
    write(None)
    c = make_client()
    assert labels(c)["Tam"]["suggest"] is None  # "the wren" holds the guarded name
    assert c.post("/api/chapter/ch1/bible", json=edit).status_code == 400
    write(["Wren"])
    assert labels(c)["Tam"]["suggest"] == "the wren"
    assert c.post("/api/chapter/ch1/bible", json=edit).status_code == 200


def listen_names(folder):
    return json.loads((folder / "ch1" / "names.json").read_text(encoding="utf-8"))


# --- ADR 0083: the bible page in the frame (Confirm on top, a To do rail) ---


@pytest.fixture
def bible_client_with_place_me(make_client, room):  # noqa: F811
    _place_draft(room / "ch1")  # one entity (char-02) needs placing
    return make_client()


@pytest.fixture
def bible_client_all_done(make_client, room):  # noqa: F811
    _sf_two_scene(room / "ch1")  # nothing to place, no entity without shots, none moved
    return make_client()


def test_bible_todo_lists_placing_then_moved_then_shotless():
    from types import SimpleNamespace

    from fleet_review.pages import bible_todo

    st = SimpleNamespace(
        entities=[
            {"id": "char-02", "needs_place": True, "speaker": "Bram", "label": "x"},
            {"id": "char-01", "speaker": "Ilse", "label": "y"},
        ]
    )
    items = bible_todo(st, shotless=["char-01"], moved=["char-01"], shown={"Ilse": "Ilse (shown)"})
    assert [i[0] for i in items] == ["#c=char-02", "#c=char-01", "#c=char-01"]
    assert items[1][1] == "Ilse (shown) was placed again: run fleet-pass2 bible --placed"
    assert items[2][1] == "Ilse (shown) has no shots: pass 2 will never see it"
    assert (
        "needs placing" in items[0][1]
        and "placed again" in items[1][1]
        and "no shots" in items[2][1]
    )


def test_confirm_is_disabled_with_the_reason_while_a_card_needs_placing(bible_client_with_place_me):
    # the server's confirm refuses a card with no description, so the page says so before the click
    html = bible_client_with_place_me.get("/chapter/ch1/bible").text
    assert (
        "id=confirm class='btn p' disabled aria-describedby=confirm-why" in html
        and "<span class=why id=confirm-why>2 characters still to mark</span>" in html
        and "(s)" not in html
    )
    # the first one to mark is open; char-02 needs placing and says so in the list panel
    assert "<article class='entity card-rule needs' id='card-char-01'" in html
    assert "data-id='char-02'>" in html and "<span class=dim>needs placing</span>" in html
    assert "class=ask" not in html


def test_confirm_is_enabled_when_nothing_is_left(bible_client_all_done):
    _answer_all(bible_client_all_done)  # every frame answered: the server's gate is open
    html = bible_client_all_done.get("/chapter/ch1/bible").text
    assert (
        "id=confirm class='btn p'>"
        in html  # enabled: no link, its text would say what Confirm does
        and "aria-describedby=confirm-why" not in html
        and "Nothing left to do" in html
    )


def test_warnings_in_to_do_do_not_disable_confirm(client, data):
    # final review I2: "no shots" (and "placed again") are warnings the server's confirm accepts, so a card that is
    # only heard can be confirmed from the page
    none = {**ENTS[1], "appearances": []}
    draft(data / "ch1", [ENTS[0], none])
    _answer_all(
        client
    )  # the frameless card needs no answers (ruling B5), the other one is answered here
    page = client.get("/chapter/ch1/bible").text
    assert (
        "has no shots" in page
        and "id=confirm class='btn p'>" in page
        and "aria-describedby=confirm-why" not in page
    )
    assert "<li data-kind='shots'><a href='#c=char-02'>" in page  # final re-review N4: quoted
    assert client.post("/api/chapter/ch1/bible", json={"action": "confirm"}).status_code == 200


def test_the_mac_shortcut_stays_on_one_line(client, data):
    # UI review M-11: the "(" sits inside the no-wrap span, so "(Cmd+S on a Mac)" never breaks before the key cap
    draft(data / "ch1", [ENTS[0]])
    page = client.get("/chapter/ch1/bible").text
    assert "<span class=nowrap>(<kbd>Cmd+S</kbd> on a Mac)</span>" in page


def test_bible_header_names_the_draft_without_a_saved_count(bible_client_with_place_me, room):  # noqa: F811
    # final review I3, ADR 0092: the prompt version (the model when the draft has none) and the date; the count of
    # done characters is the progress line's now
    import datetime

    page = bible_client_with_place_me.get("/chapter/ch1/bible").text
    head = page[: page.index("class='cols")]
    day = datetime.date.fromtimestamp((room / "ch1" / bible.DRAFT).stat().st_mtime).isoformat()
    assert f"<span>m:1 · drafted {day}</span>" in head and "cards saved" not in head


def test_a_card_with_no_shots_is_done_once_its_texts_are_written(client, data):
    none = {**ENTS[1], "appearances": []}
    draft(data / "ch1", [ENTS[0], none])
    card = _cards(client.get("/chapter/ch1/bible").text)[1]
    head = card[: card.index("</header>")]
    assert (
        "<span class='pill ok'>done</span>" in head
        and "<p class=cmeta>0 shots in 0 scenes</p>" in head
    )
    blank = {**none, "label": "", "full": ""}
    draft(data / "ch1", [ENTS[0], blank])
    card = _cards(client.get("/chapter/ch1/bible").text)[1]
    assert "<span class='pill todo'>to mark</span>" in card[: card.index("</header>")]


def test_the_bible_rail_is_to_do_then_shortcuts_then_how_folded(bible_client_with_place_me):
    # final review M6: built as every other rail, with one label for the fold
    page = bible_client_with_place_me.get("/chapter/ch1/bible").text
    rail = page[page.index("<aside class=rail") :]
    assert "Read this first" not in page
    assert (
        rail.index("<h2>To do</h2>")
        < rail.index("<h2>Shortcuts</h2>")
        < rail.index("<summary>How this page works</summary>")
    )
    assert "<h2>How this page works</h2>" not in rail


def test_the_card_has_one_frames_grid_and_no_strip_or_evidence_column(bible_client_with_place_me):
    # spec, Bible card: one captioned grid replaces the shot grid, the scene strip and the evidence column
    page = bible_client_with_place_me.get("/chapter/ch1/bible").text
    for gone in ("scene-group", "speaker-frames", "place-offer", "class=compare", "class=strip"):
        assert gone not in page, gone
    assert page.count("<div class=tgrid></div>") == 2  # bible.js fills each card's grid with tiles


def test_card_frames_merge_picked_shots_and_candidates_with_their_lines():
    strips = {"char-01": [{"scene": "ch1-s003", "listen": "/l", "frames": [
        {"shot": 5, "t": 50.0, "end": 55.0, "src": "/f5"}, {"shot": 7, "t": 60.0, "end": None, "src": None}]}]}  # fmt: skip
    cands = {"char-01": [{"scene": "ch1-s002", "shot": 2, "line": "e01:1", "t": 12.0, "end": 15.0, "src": "/f2"},
                         {"scene": "ch1-s003", "shot": 5, "line": "e01:2", "t": 50.0, "end": 55.0, "src": "/f5"}]}  # fmt: skip
    ent = {
        "id": "char-01",
        "appearances": [{"scene": "ch1-s003", "shots": [5, 7]}],
        "candidates": [1],
    }
    got = bible.card_frames([ent], strips, cands, {"e01:1": "First.", "e01:2": "Second."}, ORDER)
    rows = [(f["scene"], f["shot"], f["text"], f["picked"]) for f in got["char-01"]]
    # story order; every picked shot can be dropped now (ADR 0092), so there is no toggle field
    assert rows == [("ch1-s002", 2, "First.", False), ("ch1-s003", 5, "Second.", True),
                    ("ch1-s003", 7, "", True)]  # fmt: skip
    assert all("toggle" not in f for f in got["char-01"])
    plain = {"id": "char-02", "appearances": [{"scene": "ch1-s003", "shots": [5]}]}
    (only,) = bible.card_frames([plain], {"char-02": strips["char-01"][:1]}, {}, {}, ORDER)[
        "char-02"
    ][:1]
    assert only["picked"] and "toggle" not in only  # no candidates: picked, nothing else to say


def test_line_texts_key_the_table_by_event_and_order_with_tokens_stood_in():
    rows = [
        {"scene": "e01", "order": 3, "text": "Hello."},
        {"scene": "e01", "order": 4, "text": None},
    ]
    assert bible.line_texts(rows) == {"e01:3": "Hello."}
    assert bible.line_texts(None) == {}


def _ent(id_="char-01", picked=(("d1-s001", 1),), cands=(), **kw):
    apps = {}
    for s, n in picked:
        apps.setdefault(s, []).append(n)
    return {
        "id": id_,
        "kind": "character",
        "label": "the courier",
        "full": "A courier.",
        "speaker": None,
        "first": {"scene": "d1-s001", "shot": 1},
        "appearances": [{"scene": s, "shots": v} for s, v in apps.items()],
        "candidates": [{"scene": s, "shot": n} for s, n in cands],
        **kw,
    }


def test_marks_of_another_draft_are_ignored(store):
    ents = [_ent()]
    store.add("d1", bible.MARKS, "set", {"char-01": {"d1-s001:1": "keep"}}, based_on="old")
    assert bible.current_marks(store, "d1", "new", ents) == {}
    store.add(
        "d1",
        bible.MARKS,
        "set",
        {"char-01": {"d1-s001:1": "keep"}, "char-99": {"x:1": "keep"}},
        based_on="new",
    )
    assert bible.current_marks(store, "d1", "new", ents) == {"char-01": {"d1-s001:1": "keep"}}


def test_a_reverted_marks_row_falls_back_to_the_one_before(store):
    store.add("d1", bible.MARKS, "set", {"char-01": {"d1-s001:1": "keep"}}, based_on="s")
    c = store.add("d1", bible.MARKS, "set", {"char-01": {"d1-s001:1": "drop"}}, based_on="s")
    store.revert(c.id)
    assert bible.current_marks(store, "d1", "s", [_ent()]) == {"char-01": {"d1-s001:1": "keep"}}


def test_with_answers_and_without_scenes_return_new_maps():
    m = {"char-01": {"d1-s001:1": "keep"}}
    out = bible.with_answers(m, "char-01", {"d1-s002:3": "drop"})
    assert out == {"char-01": {"d1-s001:1": "keep", "d1-s002:3": "drop"}} and m == {
        "char-01": {"d1-s001:1": "keep"}
    }
    assert bible.without_scenes(out, "char-01", ["d1-s002"]) == {"char-01": {"d1-s001:1": "keep"}}


def test_card_frames_list_a_marked_shot_that_is_no_longer_picked():
    e = _ent(picked=(("d1-s001", 1),))
    shots = {"d1-s001": [{"shot": 1, "start": 0.0}, {"shot": 2, "start": 4.0}]}
    strips = bible.entity_strips([e], ["d1-s001"], shots, {"d1-s001": 12.0})
    out = bible.card_frames(
        [e],
        strips,
        {"char-01": []},
        {},
        ["d1-s001"],
        marks={"char-01": {"d1-s001:2": "drop"}},
        shots=shots,
    )["char-01"]
    assert [(f["scene"], f["shot"], f["picked"]) for f in out] == [
        ("d1-s001", 1, True),
        ("d1-s001", 2, False),
    ]
    assert out[1]["src"] == bible.frame_url("d1-s001", 4.0) and out[1]["end"] is None
    assert "toggle" not in out[0]


def test_flag_shown_takes_each_scenes_first_frame_then_the_rest():
    fr = [{"scene": s, "shot": n} for s in ("a", "b", "c") for n in (1, 2, 3, 4)]  # 12 frames
    shown = [(f["scene"], f["shot"]) for f in bible.flag_shown(fr) if f["shown"]]
    assert shown == [("a", 1), ("a", 2), ("a", 3), ("a", 4), ("b", 1), ("b", 2), ("b", 3), ("c", 1)]
    fr10 = [{"scene": f"s{i:02d}", "shot": 1} for i in range(10)]
    assert [f["shown"] for f in bible.flag_shown(fr10)] == [True] * 8 + [False] * 2


def test_done_needs_every_frame_answered_hidden_ones_too():
    fr = [{"scene": "a", "shot": n} for n in range(1, 13)]
    e = _ent()
    eight = {f"a:{n}": "keep" for n in range(1, 9)}
    assert not bible.done_of(e, fr, eight)
    assert bible.done_of(e, fr, {f"a:{n}": "drop" for n in range(1, 13)})
    assert not bible.done_of(
        {**e, "needs_place": True}, fr, {f"a:{n}": "keep" for n in range(1, 13)}
    )


def test_a_character_with_no_frames_is_done_once_its_texts_are_filled():
    assert bible.done_of(_ent(), [], {})
    assert not bible.done_of({**_ent(), "full": " "}, [], {})


def test_to_mark_lists_ids_in_entity_order():
    a, b = _ent("char-01"), _ent("char-02")
    fr = {"char-01": [{"scene": "a", "shot": 1}], "char-02": [{"scene": "a", "shot": 1}]}
    assert bible.to_mark([a, b], fr, {"char-02": {"a:1": "keep"}}) == ["char-01"]


def test_set_shot_removes_a_picked_non_candidate_and_adds_back_a_marked_one():
    e = _ent(picked=(("d1-s001", 1), ("d1-s001", 3)), cands=(("d1-s001", 1), ("d1-s001", 2)))
    out = bible.set_shot([e], "char-01", "d1-s001", 3, False, ["d1-s001"])
    assert out[0]["appearances"] == [{"scene": "d1-s001", "shots": [1]}]
    with pytest.raises(ValueError):
        bible.set_shot(out, "char-01", "d1-s001", 3, True, ["d1-s001"])
    back = bible.set_shot(
        out, "char-01", "d1-s001", 3, True, ["d1-s001"], also=frozenset({("d1-s001", 3)})
    )
    assert back[0]["appearances"] == [{"scene": "d1-s001", "shots": [1, 3]}]


def _frames_with(marks, shots, picked=(("d1-s001", 1),), cands=()):
    e = _ent(picked=picked, cands=cands)
    strips = bible.entity_strips([e], ["d1-s001"], shots or {}, {"d1-s001": 12.0})
    cf = {"char-01": bible.candidate_frames([e], shots or {})["char-01"]}
    return bible.card_frames(
        [e], strips, cf, {}, ["d1-s001"], marks={"char-01": marks}, shots=shots
    )["char-01"]


D1_SHOTS = {"d1-s001": [{"shot": 1, "start": 0.0}, {"shot": 2, "start": 4.0}]}


def test_card_frames_skip_malformed_and_out_of_chapter_mark_keys():
    marks = {"nocolon": "keep", "d1-s001:x": "keep", "d1-s001:\u00b2": "keep", "zz-s9:1": "keep"}
    out = _frames_with(marks, D1_SHOTS)
    assert [(f["scene"], f["shot"]) for f in out] == [("d1-s001", 1)]


def test_card_frames_list_a_marked_shot_unknown_to_the_table_without_a_frame():
    (f,) = [f for f in _frames_with({"d1-s001:9": "drop"}, D1_SHOTS) if f["shot"] == 9]
    assert (f["t"], f["end"], f["src"], f["picked"]) == (None, None, None, False)


def test_card_frames_list_a_marked_picked_or_candidate_shot_once():
    out = _frames_with(
        {"d1-s001:1": "keep", "d1-s001:2": "drop"}, D1_SHOTS, cands=(("d1-s001", 2),)
    )
    assert [(f["shot"], f["picked"]) for f in out] == [(1, True), (2, False)]


def test_card_frames_without_shots_still_list_marked_shots():
    out = _frames_with({"d1-s001:2": "drop"}, None)
    assert [(f["shot"], f["src"]) for f in out if f["shot"] == 2] == [(2, None)]


# --- ADR 0092 Task 2: the mark action, the confirm gate, split/merge and History ---


def _answer_all(c, chapter="ch1"):
    """Answer every listed frame of every card as suggested (keep a picked shot, drop the rest): one mark post per
    card, from the frames the page embeds (data-entities' `frames`, the flagged card frames)."""
    for id_, e in _embedded(c.get(f"/chapter/{chapter}/bible").text).items():
        if e["frames"]:
            answers = {bible.frame_key(f["scene"], f["shot"]): "keep" if f["picked"] else "drop"
                       for f in e["frames"]}  # fmt: skip
            r = c.post(f"/api/chapter/{chapter}/bible",
                       json={"action": "mark", "id": id_, "marks": answers})  # fmt: skip
            assert r.status_code == 200, r.text


def _mark(c, id_, marks):
    return c.post(URL, json={"action": "mark", "id": id_, "marks": marks})


def _sha(folder):
    return hashlib.sha256((folder / bible.DRAFT).read_bytes()).hexdigest()


def _marks_now(store, folder):
    st = bible.bible_state(folder, "ch1", store)
    return bible.current_marks(store, "ch1", st.draft_sha, st.entities)


# one card with 10 frames: 8 picked shots in two scenes, 2 candidates in a third
TEN = {**ENTS[0], "first": {"scene": "ch1-s001", "shot": 1},
       "appearances": [{"scene": "ch1-s001", "shots": [1, 2, 3, 4]}, {"scene": "ch1-s002", "shots": [1, 2, 3, 4]}],
       "candidates": [{"scene": "ch1-s003", "shot": 1, "line": "e:1"}, {"scene": "ch1-s003", "shot": 2, "line": "e:2"}]}  # fmt: skip
TEN_KEYS = [f"ch1-s00{s}:{n}" for s in (1, 2) for n in (1, 2, 3, 4)] + ["ch1-s003:1", "ch1-s003:2"]


def _suggested(keys):
    return {k: "drop" if k.startswith("ch1-s003") else "keep" for k in keys}


def test_keep_on_an_unpicked_candidate_writes_a_bible_row_and_a_marks_row(make_client, room, store):  # noqa: F811
    _sf_draft(room / "ch1")
    c = make_client()
    r = _mark(c, "char-01", {"ch1-s003:5": "keep"})
    assert r.status_code == 200, r.text
    got = r.json()
    rec = got["recorded"]
    assert len(rec) == 2
    assert store.get(rec[0]).target == "bible" and store.get(rec[1]).target == "bible.marks"
    ent = store.effective("ch1", bible.TARGET).value[0]
    assert {"scene": "ch1-s003", "shots": [5]} in ent["appearances"]
    assert store.get(rec[1]).based_on == _sha(room / "ch1")
    assert got["picked"] == [["ch1-s002", 2], ["ch1-s003", 5]]
    assert got["marks"] == {"ch1-s003:5": "keep"} and got["warnings"] == []


def test_keep_on_a_picked_frame_writes_only_a_marks_row(make_client, room, store):  # noqa: F811
    _sf_draft(room / "ch1")
    # ruling B2: an answer that changes no pick needs no script table
    r = _mark(make_client(table=False), "char-01", {"ch1-s002:2": "keep"})
    assert r.status_code == 200, r.text
    (only,) = r.json()["recorded"]
    assert store.get(only).target == "bible.marks"


def test_undo_reverts_both_rows(make_client, room, store):  # noqa: F811
    _sf_draft(room / "ch1")
    c = make_client()
    rec = _mark(c, "char-01", {"ch1-s003:5": "keep"}).json()["recorded"]
    for i in reversed(rec):
        assert c.post(f"/api/correction/{i}/revert").status_code == 200
    assert _embedded(c.get("/chapter/ch1/bible").text)["char-01"]["picked"] == [["ch1-s002", 2]]
    assert _marks_now(store, room / "ch1") == {}


def test_mark_uses_the_servers_current_pick(make_client, room, store):  # noqa: F811
    _sf_draft(room / "ch1")
    c = make_client()
    assert len(_mark(c, "char-01", {"ch1-s003:5": "keep"}).json()["recorded"]) == 2
    r = _mark(c, "char-01", {"ch1-s003:5": "keep"})  # a second tab that still shows it unpicked
    assert (
        r.status_code == 200 and r.json()["recorded"] == []
    )  # the same answer again: nothing new (item 8)
    ent = store.effective("ch1", bible.TARGET).value[0]
    assert ent["appearances"] == [
        {"scene": "ch1-s002", "shots": [2]},
        {"scene": "ch1-s003", "shots": [5]},
    ]


def test_a_mark_that_repeats_the_stored_answers_writes_nothing(make_client, room, store):  # noqa: F811
    _sf_draft(room / "ch1")
    c = make_client(table=False)  # an answer that changes no pick needs no table
    assert len(_mark(c, "char-01", {"ch1-s002:2": "keep"}).json()["recorded"]) == 1
    rows = len(store.history("ch1"))
    r = _mark(c, "char-01", {"ch1-s002:2": "keep"})
    assert r.status_code == 200, r.text
    assert r.json() == {"recorded": [], "picked": [["ch1-s002", 2]], "marks": {"ch1-s002:2": "keep"},
                        "warnings": []}  # fmt: skip
    assert len(store.history("ch1")) == rows


def test_drop_on_a_picked_shot_keeps_it_listed_after_a_reload(make_client, room):  # noqa: F811
    _sf_two_scene(room / "ch1")  # char-02 has no candidates, one placed shot
    c = make_client()
    r = _mark(c, "char-02", {"ch1-s003:1": "drop"})
    assert r.status_code == 200, r.text
    assert len(r.json()["recorded"]) == 2 and r.json()["picked"] == []
    e = _embedded(c.get("/chapter/ch1/bible").text)["char-02"]
    assert [(f["scene"], f["shot"], f["picked"]) for f in e["frames"]] == [("ch1-s003", 1, False)]
    assert e["marks"] == {"ch1-s003:1": "drop"}
    r = _mark(c, "char-02", {"ch1-s003:1": "keep"})  # and Keep brings it back
    assert r.status_code == 200 and r.json()["picked"] == [["ch1-s003", 1]]


def test_keep_the_rest_and_its_undo(client, data, store):
    draft(data / "ch1", [TEN])
    first = {"ch1-s001:1": "keep", "ch1-s003:2": "drop"}
    assert _mark(client, "char-01", first).status_code == 200
    rest = [k for k in TEN_KEYS if k not in first]
    r = _mark(client, "char-01", _suggested(rest))
    assert r.status_code == 200, r.text
    (row,) = r.json()["recorded"]  # nothing changes a pick: no bible row
    assert set(_marks_now(store, data / "ch1")["char-01"]) == set(TEN_KEYS)
    assert client.post(f"/api/correction/{row}/revert").status_code == 200
    assert set(TEN_KEYS) - set(_marks_now(store, data / "ch1")["char-01"]) == set(rest)


def test_confirm_refused_while_any_frame_is_unanswered(client, data):
    draft(data / "ch1", [TEN])
    frames = _embedded(client.get("/chapter/ch1/bible").text)["char-01"]["frames"]
    shown = [bible.frame_key(f["scene"], f["shot"]) for f in frames if f["shown"]]
    hidden = [bible.frame_key(f["scene"], f["shot"]) for f in frames if not f["shown"]]
    assert len(shown) == 8 and len(hidden) == 2
    assert _mark(client, "char-01", _suggested(shown + hidden[:1])).status_code == 200
    r = client.post(URL, json={"action": "confirm"})
    assert r.status_code == 400 and r.json()["detail"] == "1 character still to mark"
    assert not (data / "ch1" / bible.CONFIRMED).exists()
    assert _mark(client, "char-01", _suggested(hidden[1:])).status_code == 200
    assert client.post(URL, json={"action": "confirm"}).status_code == 200


def test_new_draft_resets_marks_and_confirm_gate(client, data):
    draft(data / "ch1")
    _answer_all(client)
    path = data / "ch1" / bible.DRAFT
    path.write_bytes(path.read_bytes() + b"\n")  # a new draft: changed bytes
    r = client.post(URL, json={"action": "confirm"})
    assert r.status_code == 400 and r.json()["detail"] == "2 characters still to mark"


def test_split_and_merge_and_marks(client, data, store):
    two = {**ENTS[0], "first": {"scene": "ch1-s001", "shot": 1},
           "appearances": [{"scene": "ch1-s001", "shots": [1]}, {"scene": "ch1-s002", "shots": [1]}]}  # fmt: skip
    draft(data / "ch1", [two, ENTS[1]])
    assert _mark(client, "char-01", {"ch1-s001:1": "keep", "ch1-s002:1": "keep"}).status_code == 200
    r = client.post(URL, json={"action": "split", "id": "char-01", "scenes": ["ch1-s002"]})
    assert r.status_code == 200, r.text
    rec = r.json()["recorded"]
    assert len(rec) == 2 and store.get(rec[1]).target == bible.MARKS
    marks = _marks_now(store, data / "ch1")
    assert marks["char-01"] == {"ch1-s001:1": "keep"} and marks.get("char-03", {}) == {}
    assert _mark(client, "char-02", {"ch1-s003:1": "keep"}).status_code == 200
    r = client.post(URL, json={"action": "merge", "keep": "char-01", "drop": "char-02"})
    assert r.status_code == 200, r.text
    assert "char-02" not in _marks_now(store, data / "ch1")


def test_a_split_without_marks_in_the_moved_scenes_writes_one_row(client, data):
    two = {**ENTS[0], "first": {"scene": "ch1-s001", "shot": 1},
           "appearances": [{"scene": "ch1-s001", "shots": [1]}, {"scene": "ch1-s002", "shots": [1]}]}  # fmt: skip
    draft(data / "ch1", [two, ENTS[1]])
    assert _mark(client, "char-01", {"ch1-s001:1": "keep"}).status_code == 200
    r = client.post(URL, json={"action": "split", "id": "char-01", "scenes": ["ch1-s002"]})
    assert r.status_code == 200 and len(r.json()["recorded"]) == 1


BAD_MARKS = 'marks maps frame keys to "keep" or "drop"'


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"id": "char-01", "marks": ["ch1-s002:2"]}, BAD_MARKS),
        ({"id": "char-01", "marks": {"ch1-s002:2": "maybe"}}, BAD_MARKS),
        ({"id": "char-01", "marks": {"ch1-s009:1": "keep"}}, "not a frame of char-01: ch1-s009:1"),
        ({"id": "char-01", "marks": {"ch1-s003:1": "keep"}}, "not a frame of char-01: ch1-s003:1"),
        ({"id": "char-99", "marks": {"ch1-s002:2": "keep"}}, "no entity char-99"),
        ({"id": "char-01", "marks": {}}, BAD_MARKS),
        ({"id": "char-01"}, BAD_MARKS),
        ({"marks": {"ch1-s002:2": "keep"}}, "no entity None"),
    ],
)
def test_bad_mark_bodies_are_400_and_write_nothing(client, data, store, body, detail):
    draft(data / "ch1")
    n = len(store.history("ch1"))
    r = client.post(URL, json={"action": "mark", **body})
    assert (
        r.status_code == 400 and r.json()["detail"] == detail
    )  # mark's own check, not "action must be"
    assert len(store.history("ch1")) == n


def test_a_pick_changing_mark_without_the_table_is_refused_and_writes_nothing(
    make_client,  # noqa: F811
    room,  # noqa: F811
    store,
):
    # ruling B2's other half: a Keep that adds a shot goes through today's shot path, table first
    _sf_draft(room / "ch1")
    r = _mark(make_client(table=False), "char-01", {"ch1-s003:5": "keep"})
    assert r.status_code == 400 and r.json()["detail"] == pass2rules.NO_SCRIPT
    assert store.history("ch1") == []


def test_a_pick_changing_mark_is_refused_by_the_checks_but_an_answer_alone_is_not(
    client, data, store
):
    # a draft whose text already holds a scene id: the checks refuse any new bible row
    bad = {**ENTS[0], "full": "Seen in ch1-s002 by the gate.",
           "candidates": [{"scene": "ch1-s003", "shot": 1, "line": "e:1"}]}  # fmt: skip
    draft(data / "ch1", [bad])
    r = _mark(client, "char-01", {"ch1-s003:1": "keep"})
    assert r.status_code == 400 and "scaffolding" in r.json()["detail"]
    assert store.history("ch1") == []
    r = _mark(
        client, "char-01", {"ch1-s002:2": "keep"}
    )  # changes no pick: only the answer is stored
    assert r.status_code == 200 and len(r.json()["recorded"]) == 1


def test_a_failed_mirror_never_leaves_a_bible_row_without_its_marks_row(
    make_client,  # noqa: F811
    room,  # noqa: F811
    store,
    monkeypatch,
):
    _place_draft(room / "ch1")
    c = make_client()
    assert c.post(URL, json=CLICK).status_code == 200  # bible.places.json now exists
    n = len(store.history("ch1"))

    def boom(*_):
        raise OSError("disk full")

    monkeypatch.setattr(bible, "mirror_places", boom)
    r = _mark(c, "char-01", {"ch1-s003:5": "keep"})  # changes a pick, so the mirror runs
    assert r.status_code == 500
    assert [x.target for x in store.history("ch1")[n:]] in ([], [bible.TARGET, bible.MARKS])


@pytest.mark.parametrize("action", ["confirm", "merge"])
def test_a_list_id_on_another_action_is_a_400_that_writes_nothing(client, data, store, action):
    draft(data / "ch1")
    _answer_all(client)
    n = len(store.history("ch1"))
    body = {"action": action, "id": ["x"], "keep": "char-01", "drop": "char-02"}
    r = client.post(URL, json=body)
    assert r.status_code == 400, r.text
    assert len(store.history("ch1")) == n and not (data / "ch1" / bible.CONFIRMED).exists()


def test_an_unknown_action_lists_mark(client, data):
    draft(data / "ch1")
    r = client.post(URL, json={"action": "nope"})
    assert r.status_code == 400
    assert r.json()["detail"] == "action must be edit, merge, split, shot, place, mark or confirm"


def test_history_names_marked_frames(store):
    from fleet_review import pages

    store.add(
        "ch1", bible.MARKS, "set", {"char-01": {"ch1-s002:2": "keep"}}, based_on="x", producer="m:1"
    )
    assert "<h2 tabindex=-1>Frame marks</h2>" in pages.history_page("ch1", store.history("ch1"))


# --- ADR 0092, task 4: one character card at a time ---


def _cards(page):
    """Each entity article's markup, from its opening tag to the next card (the last runs to the page's end)."""
    return ["<article class='entity" + p for p in page.split("<article class='entity")[1:]]


def _open(page):
    got = [c for c in _cards(page) if " hidden>" not in c[: c.index(">") + 1]]
    assert len(got) == 1, [c[:90] for c in got]
    return got[0]


def _enabled_primaries(markup):
    import re

    return [
        b
        for b in re.findall(r"<button[^>]*class='btn p[^']*'[^>]*>", markup)
        if " disabled" not in b
    ]


def test_the_first_character_still_to_mark_is_the_open_card(client, data):
    draft(data / "ch1")
    page = client.get("/chapter/ch1/bible").text
    assert "id='card-char-01'" in _open(page) and "data-open='char-01'" in page
    assert _open(page).startswith("<article class='entity card-rule needs'")
    assert _mark(client, "char-01", {"ch1-s002:2": "keep"}).status_code == 200
    page = client.get("/chapter/ch1/bible").text
    assert "id='card-char-02'" in _open(page) and "data-open='char-02'" in page
    assert len(_cards(page)) == 2


def test_the_header_has_two_rows_with_the_position_and_the_meta(client, data):
    import re

    draft(data / "ch1")
    card = _open(client.get("/chapter/ch1/bible").text)
    head = card[card.index("<header") : card.index("</header>")]
    assert (
        head.count("<div class=chead-") == 2
        and "<div class=chead-1>" in head
        and "<div class=chead-2>" in head
    )
    assert "<h2><span class=cname>the courier</span><span class=cpos> · 1 of 2</span></h2>" in head
    assert ">char-01" not in head and "badge" not in head and "<code>" not in head
    meta = re.search(r"<p class=cmeta>(.*?)</p>", head).group(1)
    assert meta == "1 shot in 1 scene" and "character" not in meta
    assert "<span class=state><span class='pill todo'>to mark</span></span>" in head
    assert "all characters" in head.lower() and "aria-expanded=false aria-controls=clist" in head
    place = {**ENTS[1], "kind": "place"}
    draft(data / "ch1", [ENTS[0], place])
    _mark(client, "char-01", {"ch1-s002:2": "keep"})
    assert "<p class=cmeta>place · 1 shot in 1 scene</p>" in _open(
        client.get("/chapter/ch1/bible").text
    )


def test_the_first_cards_previous_is_disabled_with_its_reason_in_row_two(client, data):
    draft(data / "ch1")
    cards = _cards(client.get("/chapter/ch1/bible").text)
    assert (
        "class='btn prev' disabled aria-describedby='card-char-01-prev-why'>&larr; Previous"
        in cards[0]
    )
    why = "<span class=why id='card-char-01-prev-why'>This is the first character</span>"
    assert why in cards[0][cards[0].index("<div class=chead-2>") :]
    assert "prev-why" not in cards[1] and "class='btn prev'>&larr; Previous" in cards[1]


def test_only_the_last_card_has_confirm_with_the_count_of_characters_to_mark(client, data):
    draft(data / "ch1")
    page = client.get("/chapter/ch1/bible").text
    first, last = _cards(page)
    assert "id=confirm" not in first and "class='btn p next'>Next &rarr;" in first
    assert page.count("id=confirm ") == 1 and "Next &rarr;" not in last
    assert "id=confirm class='btn p' disabled aria-describedby=confirm-why>Confirm bible" in last
    assert "<span class=why id=confirm-why>2 characters still to mark</span>" in last
    # never the open card (char-01): the next one still to mark after it
    assert "<a class=next-todo href='#c=char-02'>Go to the next one &rarr;</a>" in last
    _mark(client, "char-01", {"ch1-s002:2": "keep"})
    page = client.get("/chapter/ch1/bible").text
    assert "<span class=why id=confirm-why>1 character still to mark</span>" in page
    # char-02 is now both the open card and the only one to mark: nothing else to go to
    assert "data-open='char-02'" in page
    assert "<a class=next-todo hidden>Go to the next one &rarr;</a>" in page
    assert "next-todo href" not in page


def test_a_blank_unlinked_card_is_named_by_its_id(client, data):
    draft(data / "ch1", [ENTS[0], {**ENTS[1], "label": ""}])
    page = client.get("/chapter/ch1/bible").text
    second = _cards(page)[1]
    assert "<h2><span class=cname>char-02</span>" in second
    assert "<button type=button data-id='char-02'>char-02 <span class=dim>" in page


def test_confirm_names_the_missing_table_and_is_enabled_when_all_is_answered(
    tableless, client, data
):
    draft(data / "ch1")
    last = _cards(tableless.get("/chapter/ch1/bible").text)[-1]
    assert (
        "No script table was given (--table)" in last
        and "id=confirm class='btn p' disabled" in last
    )
    _answer_all(client)
    page = client.get("/chapter/ch1/bible").text
    assert (
        "id=confirm class='btn p'>Confirm bible" in page
        and "aria-describedby=confirm-why" not in page
    )
    assert "<a class=next-todo hidden>" in page and "next-todo href" not in page


def test_the_removed_markup_is_gone_and_the_speaker_field_is_named_plainly(client, data):
    draft(data / "ch1")
    page = client.get("/chapter/ch1/bible").text
    for gone in (
        "class=badge",
        "<code>char-",
        "class=ask",
        "card-actions",
        "Who is this",
        "<p class=sect>Frames",
    ):
        assert gone not in page, gone
    card = _open(page)
    assert "<label>Name in the script<select class=speaker" in card
    assert "<label>Label<input class=label" in card and "<textarea class=full" in card
    assert (
        "<div class='stage tiles'><div class=tgrid></div><button type=button class='btn more' hidden>"
        in card
    )
    assert "<div class=rest-row><button type=button class='btn rest' hidden>" in card


def test_the_actions_row_has_save_split_and_merge_with_the_splits_reason(client, data):
    draft(data / "ch1")
    card = _open(client.get("/chapter/ch1/bible").text)
    acts = card[card.index("<div class=actions>") :]
    assert (
        "<button type=button class='btn save'>Save</button><span class=dirty hidden>Not saved</span>"
        in acts
    )
    assert (
        "class='btn split' disabled aria-describedby='card-char-01-split-why'>Split off 0 scenes"
        in acts
    )
    assert (
        "<span class=why id='card-char-01-split-why'>Mark Splits off on the scenes to move first."
        in acts.replace("&#x27;", "'")
    )
    assert (
        "class='btn merge' aria-expanded=false>Merge into&hellip;" in acts
        and "<div class=merge-choices hidden>" in acts
    )


def test_one_enabled_primary_in_the_open_card_and_none_in_the_page_header(client, data):
    draft(data / "ch1")
    page = client.get("/chapter/ch1/bible").text
    assert len(_enabled_primaries(_open(page))) == 1
    assert "btn p" not in page[: page.index("class='cols")]


def test_the_page_embeds_frames_with_shown_flags_marks_and_done(client, data):
    draft(data / "ch1")
    _mark(client, "char-01", {"ch1-s002:2": "keep"})
    e = _embedded(client.get("/chapter/ch1/bible").text)
    assert e["char-01"]["done"] is True and e["char-02"]["done"] is False
    assert e["char-01"]["marks"] == {"ch1-s002:2": "keep"} and e["char-02"]["marks"] == {}
    (f,) = e["char-02"]["frames"]
    assert set(f) == {"scene", "shot", "t", "end", "src", "text", "picked", "shown"}
    assert (f["scene"], f["shot"], f["picked"], f["shown"]) == ("ch1-s003", 1, True, True)
    assert {"shown", "moved", "needs_place", "full", "draft", "thumb", "picked"} <= set(
        e["char-01"]
    )


def test_the_character_list_panel_counts_to_mark_and_done(client, data):
    draft(data / "ch1")
    _mark(client, "char-01", {"ch1-s002:2": "keep"})
    page = client.get("/chapter/ch1/bible").text
    start = page.index("<div id=clist")
    panel = page[
        start : page.index("<article class='entity", start)
    ]  # directly before the open card
    assert (
        panel.startswith("<div id=clist class=ref-panel hidden>") and panel.count("<article") == 0
    )
    assert "<label for=clist-q>Find a character</label>" in panel
    assert "<input id=clist-q type=search autocomplete=off>" in panel
    assert "<p class=sect>To mark (1)</p>" in panel and "<summary>Done (1)</summary>" in panel
    assert (
        "<li class=lrow><button type=button data-id='char-02'>the woman in red <span class=dim>1 frame to mark</span>"
        in panel
    )
    assert (
        panel.count("class=lrow") == 2
        and "<p class=empty hidden>No character by that name.</p>" in panel
    )
    assert start < page.index("id='card-char-02'") and "id='card-char-02'" in _open(page)


def test_the_progress_sits_above_the_cards(client, data):
    draft(data / "ch1")
    _mark(client, "char-01", {"ch1-s002:2": "keep"})
    page = client.get("/chapter/ch1/bible").text
    assert (
        "<p class=progress-line>1 of 2 characters done</p>" in page
        and "aria-valuenow=1 aria-valuemax=2" in page
    )
    assert "aria-label='1 of 2 characters done'" in page and "<i style='width:50.000%'>" in page
    assert page.index("class=progress-line") < page.index("<div class=bible")


def test_progress_html_is_the_queues_markup_and_empty_for_nothing():
    from fleet_review.pages import progress_html

    assert progress_html(0, 0, "x") == ""
    assert progress_html(1, 4, "1 of 4") == (
        "<div class=progress><p class=progress-line>1 of 4</p><div class=progress-bar role=progressbar "
        "aria-valuenow=1 aria-valuemax=4 aria-label='1 of 4'><i style='width:25.000%'></i></div></div>"
    )


def test_the_rail_links_by_character_and_holds_the_lock_and_the_acknowledgement(client, data):
    draft(data / "ch1", skipped=[{"scene": "ch1-s001", "reason": "invalid"}])
    page = client.get("/chapter/ch1/bible").text
    rail = page[page.index("<aside class=rail") :]
    fold = rail[rail.index("<summary>How this page works</summary>") :]
    fold = fold[: fold.index("</details>")]
    assert bible_confirm_lock() in fold and "id=ack-skipped" in fold
    assert "id=ack-skipped" not in page[: page.index("<aside class=rail")]
    assert "<kbd>/</kbd>" in rail and "<kbd>Ctrl+S</kbd>" in rail


def bible_confirm_lock():
    from fleet_review.pages import BIBLE_LOCK

    return BIBLE_LOCK


def test_to_do_items_link_by_character(bible_client_with_place_me):
    page = bible_client_with_place_me.get("/chapter/ch1/bible").text
    assert "<li data-kind='place'><a href='#c=char-02'>" in page


def test_a_speaker_with_a_card_gets_a_where_they_speak_fold(make_client, room):  # noqa: F811
    draft(room / "ch1")
    c = make_client()
    c.post(
        URL,
        json={
            "action": "edit",
            "id": "char-01",
            "label": "the courier",
            "full": "A courier.",
            "speaker": "Tam",
        },
    )
    cards = _cards(c.get("/chapter/ch1/bible").text)
    assert "<details class=speaks><summary>Where Tam speaks (2 frames)</summary>" in cards[0]
    assert "data-speaker='Tam'" in cards[0] and "speaks" not in cards[1]


def test_undoing_a_reverted_card_edit_mirrors_it_again(make_client, room, store):  # noqa: F811
    # the TARGET branch of mirror_places_after (the click test above covers PLACE only)
    _place_draft(room / "ch1")
    c = make_client()
    mirror = lambda: json.loads((room / "ch1" / bible.PLACES).read_text(encoding="utf-8"))
    c.post(URL, json=CLICK)
    r = c.post(URL, json={"action": "edit", "id": "char-02", "label": "the tall guard", "full": "A tall guard.",
                          "speaker": "Wren"})  # fmt: skip
    assert r.status_code == 200, r.text
    edit = store.effective("ch1", bible.TARGET).id
    assert mirror()["places"] == {}  # described: no longer a placed card
    rid = c.post(f"/api/correction/{edit}/revert").json()["recorded"][0]
    assert mirror()["places"]["char-02"]["x"] == CLICK["x"]  # the revert brings the click back
    assert c.post(f"/api/correction/{rid}/undo").status_code == 200
    assert mirror()["places"] == {}  # the undo (a copy of the edit) mirrors the edit again
