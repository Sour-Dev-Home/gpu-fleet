"""ADR 0097 amendment: `fleet-pass2 bible --seen` writes bible.seen.json beside a reviewed draft, keyed by the
draft's sha256; the review app lays its suggestions over the cards (the bible.placed.json pattern, ADR 0080) and
never trusts the file."""

import json

import pytest
from fleet_review import bible
from test_bible import ENTS, ORDER, URL, _answer_all, client, draft  # noqa: F401  (client: fixture)

S1 = {"scene": "ch1-s001", "shots": [1, 2], "level": "likely"}
S3 = {"scene": "ch1-s003", "shots": [4], "level": "possible"}
STALE = "bible.seen.json is for another draft and is ignored"


def _sidecar(folder, sha, suggestions, schema="bible-seen-v1"):
    (folder / bible.SEEN_FILE).write_text(json.dumps({"schema": schema, "draft_sha256": sha,
                                                      "suggestions": suggestions}), encoding="utf-8")  # fmt: skip


def _sugs(st):
    return {e["id"]: e.get("seen_suggestions") for e in st.entities}


def _state(folder, store):
    return bible.bible_state(folder, "ch1", store, ORDER)


def test_the_files_suggestions_reach_the_cards_of_an_edited_draft(tmp_path, store):
    folder = tmp_path / "ch1"
    draft(folder)
    sha = _state(folder, store).draft_sha
    edited = bible.edit(ENTS, "char-02", "the woman", "A woman in a red scarf.", None)
    store.add("ch1", bible.TARGET, "set", edited, based_on=sha, producer="m:1")
    _sidecar(folder, sha, {"char-01": [S1], "char-09": [S3]})  # char-09 is not a card: ignored
    st = _state(folder, store)
    assert st.edited and _sugs(st) == {"char-01": [S1], "char-02": None}
    assert st.stale_seen is False
    assert st.entities[1]["label"] == "the woman"  # the review's edit stays


def test_a_file_for_another_draft_is_ignored_and_the_page_says_so(client, data, store):  # noqa: F811
    draft(data / "ch1")
    _sidecar(data / "ch1", "0" * 64, {"char-01": [S1]})
    st = _state(data / "ch1", store)
    assert st.stale_seen is True and _sugs(st) == {"char-01": None, "char-02": None}
    page = client.get("/chapter/ch1/bible")
    assert page.status_code == 200 and STALE in page.text
    assert "fleet-pass2 bible --seen" in page.text


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        json.dumps(
            {"schema": "bible-seen-v0", "draft_sha256": "SHA", "suggestions": {"char-01": [S1]}}
        ),
        json.dumps({"schema": "bible-seen-v1", "draft_sha256": "SHA", "suggestions": [S1]}),
        json.dumps({"schema": "bible-seen-v1", "draft_sha256": "SHA"}),
    ],
)
def test_an_unreadable_file_is_ignored_whole_never_a_500(client, data, store, text):  # noqa: F811
    draft(data / "ch1")
    sha = _state(data / "ch1", store).draft_sha
    (data / "ch1" / bible.SEEN_FILE).write_text(text.replace("SHA", sha), encoding="utf-8")
    st = _state(data / "ch1", store)
    assert _sugs(st) == {"char-01": None, "char-02": None} and st.stale_seen is False
    assert client.get("/chapter/ch1/bible").status_code == 200


@pytest.mark.parametrize(
    "bad",
    [
        {**S1, "level": "certain"},
        {**S1, "shots": "1"},
        {**S1, "shots": ["1"]},
        {**S1, "shots": [True]},
        {**S1, "shots": []},
        {**S1, "scene": "ch2-s001"},
        {**S1, "scene": 3},
        {**S1, "shots": [-5]},
        {**S1, "shots": [0]},
        {**S1, "shots": [1, -5]},
        {"scene": "ch1-s001", "level": "likely"},
        "ch1-s001",
    ],
)
def test_a_bad_entry_is_ignored_and_the_good_ones_kept(client, data, store, bad):  # noqa: F811
    draft(data / "ch1")
    sha = _state(data / "ch1", store).draft_sha
    _sidecar(data / "ch1", sha, {"char-01": [bad, S3], "char-02": "not a list"})
    st = _state(data / "ch1", store)
    assert _sugs(st) == {"char-01": [S3], "char-02": None}
    assert client.get("/chapter/ch1/bible").status_code == 200


def test_a_confirmed_bible_stays_confirmed_when_the_file_appears(client, data, store):  # noqa: F811
    # ch1: confirmed before ADR 0097, then `--seen` writes the file. Unanswered suggestions are dropped at Confirm,
    # so nothing changes until an answer is given.
    folder = data / "ch1"
    draft(folder)
    _answer_all(client)
    assert client.post(URL, json={"action": "confirm"}).status_code == 200
    st = _state(folder, store)
    assert st.confirmed is True
    _sidecar(folder, st.draft_sha, {"char-01": [S1], "char-02": [S3]})
    st = _state(folder, store)
    assert st.confirmed is True and st.pending is False and _sugs(st)["char-01"] == [S1]
    assert "confirmed" in client.get("/chapter/ch1/bible").text
    # an answer is a change to confirm, as on a draft that carried the suggestions itself
    r = client.post(
        URL, json={"action": "seen", "id": "char-01", "scene": "ch1-s001", "accept": True}
    )
    assert r.status_code == 200, r.text
    assert _state(folder, store).confirmed is False
    assert client.post(URL, json={"action": "confirm"}).status_code == 200
    e = json.loads((folder / bible.CONFIRMED).read_text(encoding="utf-8"))["entities"][0]
    assert {"scene": "ch1-s001", "shots": [1, 2], "via": "seen"} in e["appearances"]
    assert _state(folder, store).confirmed is True


def test_the_page_lists_the_files_suggestions(client, data, store):  # noqa: F811
    draft(data / "ch1")
    _sidecar(data / "ch1", _state(data / "ch1", store).draft_sha, {"char-01": [S1]})
    assert "Seen without speaking" in client.get("/chapter/ch1/bible").text


def test_a_merge_after_the_file_keeps_both_cards_suggestions(client, data, store):  # noqa: F811
    # the overlay merges with the card's own suggestions, so a merged card keeps what the dropped card brought
    draft(data / "ch1")
    _sidecar(
        data / "ch1", _state(data / "ch1", store).draft_sha, {"char-01": [S1], "char-02": [S3]}
    )
    r = client.post(URL, json={"action": "merge", "keep": "char-01", "drop": "char-02"})
    assert r.status_code == 200, r.text
    assert _sugs(_state(data / "ch1", store)) == {"char-01": [S1, S3]}


# ---- review fixes: a hostile file, answers per shot, merged-away ids, shot checks ----

DEEP = '{"schema": "bible-seen-v1", "suggestions": ' + "[" * 100_000 + "]" * 100_000 + "}"


def _file(entry):
    return json.dumps(
        {"schema": "bible-seen-v1", "draft_sha256": "SHA", "suggestions": {"char-01": [entry, S3]}}
    )


@pytest.mark.parametrize(
    "text",
    [_file({**S1, "scene": ["ch1-s001"]}), _file({**S1, "scene": {"a": 1}}), DEEP],
    ids=["list-scene", "dict-scene", "deep"],
)
def test_a_hostile_file_never_breaks_a_page(client, data, store, text):  # noqa: F811
    draft(data / "ch1")
    sha = _state(data / "ch1", store).draft_sha
    (data / "ch1" / bible.SEEN_FILE).write_text(text.replace("SHA", sha), encoding="utf-8")
    for url in ("/chapter/ch1/bible", "/chapter/ch1", "/"):
        assert client.get(url).status_code == 200, url
    assert _sugs(_state(data / "ch1", store))["char-02"] is None


def test_a_manifest_csv_cannot_parse_never_breaks_a_page(client, data, store):  # noqa: F811
    # re-review, 2026-12-08: a field over csv's 131072-char limit raised csv.Error past read_shots' except
    draft(data / "ch1")
    _sidecar(data / "ch1", _state(data / "ch1", store).draft_sha, {"char-02": [S3]})
    (data / "ch1-s003").mkdir(exist_ok=True)
    (data / "ch1-s003" / "manifest.tsv").write_text(
        "shot\tstart\tend\n1\t0\t" + "9" * 200_000 + "\n", encoding="utf-8"
    )
    for url in ("/chapter/ch1", "/"):  # pages that show no frames are untouched
        assert client.get(url).status_code == 200, url
    r = client.get(
        "/chapter/ch1/bible"
    )  # the page that draws the frames names the broken file (app-wide rule)
    assert (
        r.status_code == 500
        and r.text.startswith("pipeline file problem:")
        and "manifest.tsv" in r.text
    )


def _seen_rows(store):
    return [c.value for c in store.history("ch1") if c.target == bible.SEEN and c.kind != "revert"]


def test_an_answer_covers_only_the_shots_it_was_given_for(client, data, store):  # noqa: F811
    folder = data / "ch1"
    draft(folder)
    sha = _state(folder, store).draft_sha
    _sidecar(folder, sha, {"char-02": [S3]})  # ch1-s003 shots [4]
    _answer_all(client)
    body = {"action": "seen", "id": "char-02", "scene": "ch1-s003", "accept": True, "shots": [99]}
    assert client.post(URL, json=body).status_code == 200
    assert _seen_rows(store)[-1]["shots"] == [4]  # from the card, never from the client
    assert client.post(URL, json={"action": "confirm"}).status_code == 200
    seen = [a for a in json.loads((folder / bible.CONFIRMED).read_text(encoding="utf-8"))["entities"][1]
            ["appearances"] if a["via"] == "seen"]  # fmt: skip
    assert seen == [{"scene": "ch1-s003", "shots": [4], "via": "seen"}]
    # a rerun of --seen adds shot 7: the "On screen" was given for [4] only, so the scene is unanswered again
    _sidecar(folder, sha, {"char-02": [{**S3, "shots": [4, 7]}]})
    st = _state(folder, store)
    assert bible.current_seen(store, "ch1", sha, st.entities) == {}
    assert client.post(URL, json={"action": "confirm"}).status_code == 200
    e = json.loads((folder / bible.CONFIRMED).read_text(encoding="utf-8"))["entities"][1]
    assert [a for a in e["appearances"] if a["via"] == "seen"] == []


def test_a_legacy_answer_without_shots_still_counts(tmp_path, store):
    folder = tmp_path / "ch1"
    draft(folder, [ENTS[0], {**ENTS[1], "seen_suggestions": [S3]}])
    st = _state(folder, store)
    store.add("ch1", bible.SEEN, "set", {"id": "char-02", "scene": "ch1-s003", "accept": True},
              based_on=st.draft_sha, producer="m:1")  # fmt: skip
    assert bible.current_seen(store, "ch1", st.draft_sha, st.entities) == {
        "char-02": {"ch1-s003": True}
    }


def test_a_merge_records_the_shots_on_the_answers_it_writes(client, data, store):  # noqa: F811
    draft(data / "ch1")
    sha = _state(data / "ch1", store).draft_sha
    _sidecar(data / "ch1", sha, {"char-02": [S3]})
    body = {"action": "seen", "id": "char-02", "scene": "ch1-s003", "accept": True}
    assert client.post(URL, json=body).status_code == 200
    r = client.post(URL, json={"action": "merge", "keep": "char-01", "drop": "char-02"})
    assert r.status_code == 200, r.text
    assert _seen_rows(store)[-1] == {
        "id": "char-01",
        "scene": "ch1-s003",
        "accept": True,
        "shots": [4],
    }
    st = _state(data / "ch1", store)
    assert bible.current_seen(store, "ch1", sha, st.entities) == {"char-01": {"ch1-s003": True}}


SPEAKERS = [{**ENTS[0], "speaker": "Tam"}, {**ENTS[1], "speaker": "Wren"}]


@pytest.mark.parametrize("keep", ["char-01", "char-02"])
def test_a_merged_away_id_goes_to_the_card_holding_its_speaker(tmp_path, store, keep):
    folder = tmp_path / "ch1"
    draft(folder, SPEAKERS)
    sha = _state(folder, store).draft_sha
    drop = "char-02" if keep == "char-01" else "char-01"
    store.add("ch1", bible.TARGET, "set", bible.merge(SPEAKERS, keep, drop, ORDER),
              based_on=sha, producer="m:1")  # fmt: skip
    _sidecar(folder, sha, {drop: [S3], "char-09": [S1]})  # char-09 was never a card: ignored
    assert _sugs(_state(folder, store)) == {keep: [S3]}


def test_a_merged_away_id_without_a_speaker_is_ignored(tmp_path, store):
    folder = tmp_path / "ch1"
    draft(folder)
    sha = _state(folder, store).draft_sha
    store.add("ch1", bible.TARGET, "set", bible.merge(ENTS, "char-01", "char-02", ORDER),
              based_on=sha, producer="m:1")  # fmt: skip
    _sidecar(folder, sha, {"char-02": [S3]})
    assert _sugs(_state(folder, store)) == {"char-01": None}


def test_confirm_writes_no_seen_shot_the_manifest_does_not_list(client, data, store):  # noqa: F811
    from test_listen import manifest

    folder = data / "ch1"
    draft(folder)
    (data / "ch1-s003").mkdir(exist_ok=True)
    (data / "ch1-s003" / "manifest.tsv").write_text(
        manifest((30.0, 5.0), (35.0, 5.0)), encoding="utf-8"
    )
    _sidecar(folder, _state(folder, store).draft_sha,
             {"char-02": [{**S3, "shots": [2, 10**30]}]})  # fmt: skip
    _answer_all(client)
    body = {"action": "seen", "id": "char-02", "scene": "ch1-s003", "accept": True}
    assert client.post(URL, json=body).status_code == 200
    assert client.post(URL, json={"action": "confirm"}).status_code == 200
    e = json.loads((folder / bible.CONFIRMED).read_text(encoding="utf-8"))["entities"][1]
    assert [a for a in e["appearances"] if a["via"] == "seen"] == [
        {"scene": "ch1-s003", "shots": [2], "via": "seen"}
    ]
    assert _state(folder, store).confirmed is True  # the confirmed check uses the same manifest
