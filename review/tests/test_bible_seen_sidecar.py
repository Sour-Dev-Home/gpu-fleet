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
