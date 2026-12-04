import hashlib
import json

from fleet_review import bible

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


def draft(folder, entities=ENTS, skipped=None):
    folder.mkdir(parents=True, exist_ok=True)
    doc = {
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


def test_the_page_and_the_queue(client, data):
    draft(data / "ch1")
    q = client.get("/api/queue").json()
    assert {
        "scene": "ch1-s001",
        "panel": "bible",
        "rank": 5,
        "reason": "bible not confirmed",
        "url": "/chapter/ch1/bible",
    } in q
    page = client.get("/chapter/ch1/bible").text
    assert "the courier" in page and "char-01" in page
    r = client.post("/api/chapter/ch1/bible", json={"action": "confirm"})
    assert r.status_code == 200 and (data / "ch1" / "bible.json").is_file()
    assert all(i["panel"] != "bible" for i in client.get("/api/queue").json())


def test_edit_then_confirm_through_the_routes_keeps_the_edit(client, data):
    draft(data / "ch1")
    url = "/api/chapter/ch1/bible"
    r = client.post(
        url, json={"action": "edit", "id": "char-01", "label": "the courier", "full": "Edited."}
    )
    assert r.status_code == 200
    assert client.post(url, json={"action": "confirm"}).status_code == 200
    doc = json.loads((data / "ch1" / "bible.json").read_text(encoding="utf-8"))
    assert doc["entities"][0]["full"] == "Edited."
    assert "Edited." in client.get("/chapter/ch1/bible").text


def test_confirm_hashes_the_raw_draft_bytes(client, data):
    draft(data / "ch1")
    path = data / "ch1" / bible.DRAFT
    path.write_bytes(path.read_bytes() + b"\n\n")  # bytes json.dumps would never reproduce
    raw = path.read_bytes()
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
    assert client.post(url, json={"action": "confirm"}).status_code == 200
    doc = json.loads((data / "ch1" / "bible.json").read_text(encoding="utf-8"))
    assert [e["id"] for e in doc["entities"]] == ["char-01", "char-03"]


def test_skipped_scenes_show_in_a_banner_and_confirm_needs_an_acknowledgement(client, data):
    draft(data / "ch1", skipped=[{"scene": "ch1-s001", "reason": "no_answer"}])
    page = client.get("/chapter/ch1/bible").text
    assert "1 scene(s) were not read" in page and "ch1-s001 (no_answer)" in page
    url = "/api/chapter/ch1/bible"
    r = client.post(url, json={"action": "confirm"})
    assert r.status_code == 400 and not (data / "ch1" / "bible.json").exists()
    r = client.post(url, json={"action": "confirm", "ack_skipped": True})
    assert r.status_code == 200 and (data / "ch1" / "bible.json").is_file()


LAST = "Pass 2 still uses the bible you last confirmed until you confirm again."


def test_the_page_says_pass_2_uses_the_last_confirmed_bible_while_edits_are_pending(client, data):
    draft(data / "ch1")
    url = "/api/chapter/ch1/bible"
    assert LAST not in client.get("/chapter/ch1/bible").text  # never confirmed
    client.post(url, json={"action": "confirm"})
    assert LAST not in client.get("/chapter/ch1/bible").text  # confirmed, nothing pending
    r = client.post(
        url, json={"action": "edit", "id": "char-01", "label": "the courier", "full": "Later."}
    )
    assert r.status_code == 200
    assert LAST in client.get("/chapter/ch1/bible").text  # edits pending over a confirmed bible
    client.post(url, json={"action": "confirm"})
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
    r = client.post("/api/chapter/ch1/bible", json={"action": "confirm"})
    assert r.status_code == 500
    assert [c for c in store.history("ch1") if c.target == bible.TARGET] == []


def test_no_draft_is_a_404_page_and_route(client, data):
    assert client.get("/chapter/ch1/bible").status_code == 404
    assert client.post("/api/chapter/ch1/bible", json={"action": "confirm"}).status_code == 404
