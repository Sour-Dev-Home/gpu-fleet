"""ADR 0097: the event data suggests where a character is seen silent; the reviewer confirms each scene with one
click (a `seen` correction against the draft's hash); bible.json's appearances carry `via`."""

import json

import pytest
from fleet_review import bible
from test_bible import ENTS, ORDER, URL, _answer_all, _embedded, client, draft  # noqa: F401  (client: fixture)

SUGS = [
    {"scene": "ch1-s001", "shots": [1, 2], "level": "possible"},
    {"scene": "ch1-s002", "shots": [2, 3], "level": "likely"},  # shot 2 is spoken: spoken wins
    {"scene": "ch1-s003", "shots": [4], "level": "likely"},
]
SEEN_ENTS = [{**ENTS[0], "seen_suggestions": SUGS}, ENTS[1]]


def _confirmed(data):
    return json.loads((data / "ch1" / bible.CONFIRMED).read_text(encoding="utf-8"))


# ---- the rules, without the app ----


def test_with_seen_adds_accepted_scenes_as_seen_and_marks_the_rest_spoken():
    out = bible.with_seen(
        SEEN_ENTS, {"char-01": {"ch1-s001": True, "ch1-s002": True, "ch1-s003": False}}, ORDER
    )
    e = out[0]
    assert e["appearances"] == [
        {"scene": "ch1-s001", "shots": [1, 2], "via": "seen"},
        {"scene": "ch1-s002", "shots": [2], "via": "spoken"},
        {"scene": "ch1-s002", "shots": [3], "via": "seen"},
    ]
    # the listener meets them where they are first on screen, not where they first speak
    assert e["first"] == {"scene": "ch1-s001", "shot": 1}
    assert (
        "seen_suggestions" not in e
    )  # unanswered and rejected suggestions do not reach bible.json
    assert out[1]["appearances"] == [{"scene": "ch1-s003", "shots": [1], "via": "spoken"}]
    assert SEEN_ENTS[0]["appearances"] == [
        {"scene": "ch1-s002", "shots": [2]}
    ]  # the input is not changed


def test_a_seen_suggestion_whose_shots_are_all_spoken_adds_nothing():
    ents = [
        {**ENTS[0], "seen_suggestions": [{"scene": "ch1-s002", "shots": [2], "level": "likely"}]}
    ]
    out = bible.with_seen(ents, {"char-01": {"ch1-s002": True}}, ORDER)
    assert out[0]["appearances"] == [{"scene": "ch1-s002", "shots": [2], "via": "spoken"}]
    assert out[0]["first"] == ENTS[0]["first"]


@pytest.mark.parametrize(
    ("id_", "scene", "accept", "says"),
    [
        ("char-09", "ch1-s001", True, "no entity"),
        ("char-01", "ch1-s009", True, "not a seen suggestion"),
        ("char-02", "ch1-s001", True, "not a seen suggestion"),
        ("char-01", "ch1-s001", "yes", "true or false"),
    ],
)
def test_check_seen_refuses_what_cannot_be_an_answer(id_, scene, accept, says):
    with pytest.raises((ValueError, TypeError), match=says):
        bible.check_seen(SEEN_ENTS, id_, scene, accept)


def test_an_old_bible_json_without_via_still_reads_as_confirmed(tmp_path, store):
    # ch1's confirmed bible.json was written before ADR 0097: its appearances have no `via`
    folder = tmp_path / "ch1"
    draft(folder)
    st = bible.bible_state(folder, "ch1", store)
    (folder / bible.CONFIRMED).write_text(json.dumps({"schema": "bible-v1", "chapter": "ch1",
                                                       "draft_sha256": st.draft_sha, "entities": ENTS}),
                                           encoding="utf-8")  # fmt: skip
    assert bible.bible_state(folder, "ch1", store).confirmed is True


# ---- through the app ----


def _seen(c, scene, accept, id_="char-01"):
    return c.post(URL, json={"action": "seen", "id": id_, "scene": scene, "accept": accept})


def test_each_suggestion_carries_its_shots_frames_so_the_reviewer_can_look():
    # the maintainer, 2026-12-08: "add the thumbnails" - deciding "On screen" needs the frame, not a scene link
    from test_bible import SHOTS

    rows = bible.seen_rows({"seen_suggestions": [SUGS[1], SUGS[2]]}, {}, SHOTS)
    assert [r["frames"] for r in rows] == [
        [{"shot": 2, "t": 15.0, "end": 20.25, "src": "/media/ch1-s002/frame?t=15.000"},
         {"shot": 3, "t": 20.25, "end": None, "src": "/media/ch1-s002/frame?t=20.250"}],
        [{"shot": 4, "t": None, "end": None, "src": None}],  # a shot the manifest lacks: listed, no frame
    ]  # fmt: skip


def test_the_page_draws_a_thumbnail_per_suggested_shot(client, data):  # noqa: F811
    from test_listen import manifest

    draft(data / "ch1", SEEN_ENTS)
    (data / "ch1-s002").mkdir(exist_ok=True)
    (data / "ch1-s002" / "manifest.tsv").write_text(
        manifest((10.0, 5.0), (15.0, 5.0), (20.0, 5.0)), encoding="utf-8"
    )
    page = client.get("/chapter/ch1/bible").text
    row = page.split("<li class='seen-sug' data-scene='ch1-s002'>")[1].split("</li>")[0]
    # shot 2 is spoken there: not asked about (with_seen would drop it anyway)
    assert (
        "data-scene='ch1-s002' data-t='15.000'" not in row
        and "data-scene='ch1-s002' data-t='20.000'" in row
    )
    assert "src='/media/ch1-s002/frame?t=20.000'" in row and "data-kind=shot" in row
    assert "1 shot · likely" in row


def test_a_suggested_shot_the_character_speaks_in_is_not_listed():
    from test_bible import SHOTS

    e = {
        "appearances": [{"scene": "ch1-s002", "shots": [2]}],
        "seen_suggestions": [SUGS[1], SUGS[2]],
    }
    rows = bible.seen_rows(e, {}, SHOTS)
    assert [(r["scene"], r["shots"], [f["shot"] for f in r["frames"]]) for r in rows] == [
        ("ch1-s002", [3], [3]),
        ("ch1-s003", [4], [4]),
    ]
    # a suggestion whose shots are all spoken has nothing to ask
    e["appearances"].append({"scene": "ch1-s003", "shots": [4]})
    assert [r["scene"] for r in bible.seen_rows(e, {}, SHOTS)] == ["ch1-s002"]


def test_a_card_seen_on_screen_is_not_warned_as_having_no_shots(client, data):  # noqa: F811
    # the maintainer, 2026-12-08: a character only ever seen silent still reaches pass 2, so an accepted seen scene
    # counts as shots; an unanswered or rejected one does not
    silent = {**ENTS[1], "appearances": [],
              "seen_suggestions": [{"scene": "ch1-s002", "shots": [3], "level": "likely"}]}  # fmt: skip
    draft(data / "ch1", [ENTS[0], silent])
    no_shots = f"{silent['label']} has no shots: pass 2 will never see it"
    assert no_shots in client.get("/chapter/ch1/bible").text
    r = _seen(client, "ch1-s002", False, silent["id"])
    assert no_shots in client.get("/chapter/ch1/bible").text
    r = _seen(client, "ch1-s002", True, silent["id"])
    assert r.status_code == 200, r.text
    assert no_shots not in client.get("/chapter/ch1/bible").text
    _answer_all(client)
    r = client.post(URL, json={"action": "confirm"})
    assert r.status_code == 200 and r.json()["warnings"] == []


def test_a_seen_click_is_a_correction_and_confirm_writes_it(client, data, store):  # noqa: F811
    # the latest answer per scene wins; an unanswered one is left out
    draft(data / "ch1", SEEN_ENTS)
    r = _seen(client, "ch1-s001", False)
    assert r.status_code == 200, r.text
    first = r.json()["recorded"][0]
    row = next(c for c in store.history("ch1") if c.id == first)
    assert row.target == bible.SEEN and row.value == {
        "id": "char-01",
        "scene": "ch1-s001",
        "accept": False,
        "shots": [1, 2],  # the shots the answer covers (ADR 0097 amendment)
    }
    assert _seen(client, "ch1-s001", True).status_code == 200  # changes its mind: the latest wins
    assert _seen(client, "ch1-s003", False).status_code == 200
    # ch1-s002 stays unanswered: it does not block Confirm and is left out
    _answer_all(client)
    assert client.post(URL, json={"action": "confirm"}).status_code == 200
    e = _confirmed(data)["entities"][0]
    assert e["appearances"] == [{"scene": "ch1-s001", "shots": [1, 2], "via": "seen"},
                                {"scene": "ch1-s002", "shots": [2], "via": "spoken"}]  # fmt: skip
    assert e["first"] == {"scene": "ch1-s001", "shot": 1} and "seen_suggestions" not in e
    assert "confirmed" in client.get("/chapter/ch1/bible").text
    st = bible.bible_state(data / "ch1", "ch1", store, ORDER)
    assert st.confirmed is True
    # an answer after Confirm leaves bible.json behind, as an edit does
    assert _seen(client, "ch1-s002", True).status_code == 200
    assert bible.bible_state(data / "ch1", "ch1", store, ORDER).confirmed is False


def test_reverting_a_seen_click_takes_the_answer_back(client, data, store):  # noqa: F811
    draft(data / "ch1", SEEN_ENTS)
    one = _seen(client, "ch1-s003", True).json()["recorded"][0]
    sha = bible.bible_state(data / "ch1", "ch1", store).draft_sha
    assert bible.current_seen(store, "ch1", sha, SEEN_ENTS) == {"char-01": {"ch1-s003": True}}
    assert client.post(f"/api/correction/{one}/revert").status_code == 200
    assert bible.current_seen(store, "ch1", sha, SEEN_ENTS) == {}


def test_a_click_made_on_another_draft_is_no_answer(client, data, store):  # noqa: F811
    draft(data / "ch1", SEEN_ENTS)
    _seen(client, "ch1-s003", True)
    draft(data / "ch1", [{**SEEN_ENTS[0], "label": "the courier again"}, ENTS[1]])
    sha = bible.bible_state(data / "ch1", "ch1", store).draft_sha
    assert bible.current_seen(store, "ch1", sha, SEEN_ENTS) == {}


@pytest.mark.parametrize(
    "body",
    [
        {"action": "seen", "id": "char-01", "scene": "ch1-s009", "accept": True},
        {"action": "seen", "id": "char-02", "scene": "ch1-s001", "accept": True},
        {"action": "seen", "id": "char-01", "scene": "ch1-s001", "accept": 1},
        {"action": "seen", "id": "char-01", "scene": "ch1-s001"},
    ],
)
def test_a_bad_seen_click_is_a_400_with_nothing_logged(client, data, store, body):  # noqa: F811
    draft(data / "ch1", SEEN_ENTS)
    r = client.post(URL, json=body)
    assert r.status_code == 400, r.text
    assert [c for c in store.history("ch1") if c.target == bible.SEEN] == []


def test_the_page_lists_each_cards_suggestions_likely_first_with_the_saved_answer(client, data):  # noqa: F811
    draft(data / "ch1", SEEN_ENTS)
    _seen(client, "ch1-s001", False)
    page = client.get("/chapter/ch1/bible").text
    e = _embedded(page)["char-01"]
    assert [(s["scene"], s["level"], s["answer"]) for s in e["seen"]] == [
        ("ch1-s002", "likely", None), ("ch1-s003", "likely", None), ("ch1-s001", "possible", False),
    ]  # fmt: skip
    assert _embedded(page)["char-02"]["seen"] == []
    assert page.count("class='seen-sug'") == 3  # one row per suggested scene, server-rendered


def test_history_keeps_one_live_answer_per_character_and_scene(client, data):  # noqa: F811
    draft(data / "ch1", SEEN_ENTS)
    one = _seen(client, "ch1-s001", True).json()["recorded"][0]
    two = _seen(client, "ch1-s003", False).json()["recorded"][0]
    page = client.get("/history/ch1").text
    assert "Seen without speaking" in page
    # a later answer for another scene does not take the first one's Revert away
    assert f"data-revert='{one}'" in page and f"data-revert='{two}'" in page
    three = _seen(client, "ch1-s001", False).json()["recorded"][0]
    page = client.get("/history/ch1").text
    assert f"data-revert='{one}'" not in page and f"data-revert='{three}'" in page


def test_merging_keeps_both_cards_suggestions_and_a_split_off_card_gets_none():
    a = {**ENTS[0], "seen_suggestions": [{"scene": "ch1-s001", "shots": [1], "level": "possible"}]}
    b = {**ENTS[1], "seen_suggestions": [{"scene": "ch1-s001", "shots": [2], "level": "likely"},
                                         {"scene": "ch1-s002", "shots": [4], "level": "possible"}]}  # fmt: skip
    kept = bible.merge([a, b], "char-01", "char-02", ORDER)[0]
    assert kept["seen_suggestions"] == [{"scene": "ch1-s001", "shots": [1, 2], "level": "likely"},
                                        {"scene": "ch1-s002", "shots": [4], "level": "possible"}]  # fmt: skip
    two = {
        **kept,
        "appearances": [{"scene": "ch1-s002", "shots": [2]}, {"scene": "ch1-s003", "shots": [1]}],
    }
    out = bible.split([two], "char-01", ["ch1-s003"], ORDER)
    new = next(e for e in out if e["id"] != "char-01")
    assert "seen_suggestions" not in new


# ---- a merge carries the answers (ADR 0097) ----

A = {
    **ENTS[0],
    "seen_suggestions": [
        {"scene": "ch1-s001", "shots": [1], "level": "likely"},
        {"scene": "ch1-s003", "shots": [4], "level": "possible"},
    ],
}
B = {**ENTS[1], "seen_suggestions": [{"scene": "ch1-s001", "shots": [1, 2], "level": "possible"},
                                     {"scene": "ch1-s002", "shots": [3], "level": "likely"}]}  # fmt: skip


def test_merge_answers_carry_over_keep_wins_and_grown_scenes_are_cleared():
    before = [A, B]
    after = bible.merge(before, "char-01", "char-02", ORDER)
    answers = {"char-01": {"ch1-s001": True, "ch1-s003": False},
               "char-02": {"ch1-s001": False, "ch1-s002": True}}  # fmt: skip
    got = bible.merged_answers(before, after, answers, "char-01", "char-02")
    # s001 grew from [1] to [1, 2] under the kept card's answer: unanswered again; s002 comes from the dropped card
    assert got == {"ch1-s002": True, "ch1-s003": False}
    same = bible.merged_answers(
        before,
        after,
        {"char-01": {"ch1-s001": True}, "char-02": {"ch1-s001": False}},
        "char-01",
        "char-02",
    )
    assert same == {}  # nothing but the grown scene
    ungrown = [
        {**A, "seen_suggestions": [{"scene": "ch1-s001", "shots": [1, 2], "level": "likely"}]},
        B,
    ]
    both = bible.merged_answers(ungrown, bible.merge(ungrown, "char-01", "char-02", ORDER),
                                {"char-01": {"ch1-s001": True}, "char-02": {"ch1-s001": False}},
                                "char-01", "char-02")  # fmt: skip
    assert both == {"ch1-s001": True}  # both answered, no new shots: the kept card's answer wins
    # only the dropped card answered s001 and it held shot 1 of the merged [1, 2]: the answer never covered shot 2,
    # so the scene is unanswered again (an answer covers only the shots it was given for)
    reverse = bible.merge(before, "char-02", "char-01", ORDER)
    dropped_only = bible.merged_answers(
        before, reverse, {"char-01": {"ch1-s001": True}}, "char-02", "char-01"
    )
    assert dropped_only == {}
    # and where the dropped card's answer covered every shot of the merged scene, it carries over
    covering = bible.merged_answers(
        before, after, {"char-02": {"ch1-s001": False}}, "char-01", "char-02"
    )
    assert covering == {"ch1-s001": False}


def test_merging_in_the_app_keeps_the_dropped_cards_answers(client, data, store):  # noqa: F811
    draft(data / "ch1", [A, B])
    assert _seen(client, "ch1-s003", False).status_code == 200  # on char-01
    r = client.post(
        URL, json={"action": "seen", "id": "char-02", "scene": "ch1-s002", "accept": True}
    )
    assert r.status_code == 200, r.text
    assert _seen(client, "ch1-s001", True).status_code == 200  # char-01's [1]: will grow
    r = client.post(URL, json={"action": "merge", "keep": "char-01", "drop": "char-02"})
    assert r.status_code == 200, r.text
    st = bible.bible_state(data / "ch1", "ch1", store, ORDER)
    assert bible.current_seen(store, "ch1", st.draft_sha, st.entities) == {
        "char-01": {"ch1-s002": True, "ch1-s003": False}
    }
