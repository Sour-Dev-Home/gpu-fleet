# ruff: noqa: F811
"""ADR 0116, wired: an open on-screen suggestion shows in the queue, the pass 2 page and the pipeline, and stops the
export of its scene. Invented text only."""

import hashlib

from fleet_review import bible, export, pass2review, pass2rules, pipeline_state
from fleet_review.runner import Runner
from test_bible import ORDER, URL, client, draft  # noqa: F401  (client: fixture)
from test_bible_seen import SEEN_ENTS, SUGS, _seen
from test_hand_made import ENTRIES, hand  # noqa: F401  (hand: fixture)

NAMED = [{**SEEN_ENTS[0], "speaker": "Protagonist"}, {**SEEN_ENTS[1], "speaker": "Gallica"}]


def reviewed(hand_dir, store):
    sha = hashlib.sha256((hand_dir / "pass2.json").read_bytes()).hexdigest()
    texts = {"entries": [
        {"id": e["id"], "brief": e["brief"], "full": e["full"]}
        | ({"importance": e["importance"]} if e["type"] in pass2rules.PROPOSES else {})
        for e in ENTRIES
    ]}  # fmt: skip
    store.add("ch1-s002", pass2review.TEXTS, "confirm", texts, based_on=sha)


def _sha(data, store):
    return bible.bible_state(data / "ch1", "ch1", store, ORDER).draft_sha


def test_a_stale_answer_is_open_in_the_chapter_view(data, store):
    draft(data / "ch1", NAMED)
    sha = _sha(data, store)
    store.add(
        "ch1",
        bible.SEEN,
        "set",
        {"id": "char-01", "scene": "ch1-s003", "accept": True, "shots": [4, 5]},
        based_on=sha,
    )  # a later suggestion run changed the shots (now [4])
    store.add(
        "ch1",
        bible.SEEN,
        "set",
        {"id": "char-01", "scene": "ch1-s002", "accept": True, "shots": [2, 3]},
        based_on=sha,
    )
    got = bible.open_by_scene(data / "ch1", "ch1", store, ORDER)
    assert got["ch1-s003"] == [("char-01", bible.UNANSWERED, "Protagonist")]
    assert got["ch1-s002"] == [
        ("char-01", bible.UNCONFIRMED, "Protagonist")
    ]  # answered, bible.json not written yet


def test_answers_on_an_older_draft_are_unanswered_again(data, store):
    draft(data / "ch1", NAMED)
    old = _sha(data, store)
    store.add("ch1", bible.SEEN, "set", {"id": "char-01", "scene": "ch1-s001", "accept": False, "shots": [1, 2]},
              based_on=old)  # fmt: skip
    assert "ch1-s001" not in {
        sc
        for sc, v in bible.open_by_scene(data / "ch1", "ch1", store, ORDER).items()
        if ("char-01", bible.UNANSWERED, "Protagonist") in v
    }  # answered on this draft: closed
    draft(
        data / "ch1", [{**NAMED[0], "label": "the courier again"}, NAMED[1]]
    )  # a new draft: a new sha
    assert _sha(data, store) != old
    got = bible.open_by_scene(data / "ch1", "ch1", store, ORDER)
    assert ("char-01", bible.UNANSWERED, "Protagonist") in got["ch1-s001"]


def test_a_card_merged_away_asks_nothing_more(data, store, client):
    both = [
        {**SEEN_ENTS[0], "seen_suggestions": SUGS},
        {
            **SEEN_ENTS[1],
            "seen_suggestions": [{"scene": "ch1-s001", "shots": [1, 2], "level": "possible"}],
        },
    ]
    draft(data / "ch1", both)
    assert any(
        i == "char-02"
        for v in bible.open_by_scene(data / "ch1", "ch1", store, ORDER).values()
        for i, _, _ in v
    )
    assert (
        client.post(URL, json={"action": "merge", "keep": "char-01", "drop": "char-02"}).status_code
        == 200
    )
    got = bible.open_by_scene(data / "ch1", "ch1", store, ORDER)
    assert got and not any(i == "char-02" for v in got.values() for i, _, _ in v)


def test_the_export_refuses_a_scene_with_an_open_answer_and_names_the_person(
    hand, data, store, capsys
):
    reviewed(hand, store)
    draft(data / "ch1", NAMED)
    export.export(data, store)
    assert not (hand / "scene-card.json").exists()
    out = capsys.readouterr().out
    assert "ch1-s002: scene card refused: Answer who is on screen in ch1-s002: Protagonist." in out
    assert (
        "/chapter/ch1/bible#char-01" in out and "char-01:" not in out and "the courier" not in out
    )


def test_an_unreadable_draft_or_bible_holds_its_scenes_and_names_the_file(
    hand, data, store, capsys
):
    reviewed(hand, store)
    draft(data / "ch1", NAMED)
    (data / "ch1" / bible.CONFIRMED).write_text("{not json", encoding="utf-8")
    export.export(data, store)
    assert not (hand / "scene-card.json").exists()
    assert f"ch1-s002: scene card refused: ch1-s002 is held because the story bible cannot be read: {bible.CONFIRMED} does not parse" in capsys.readouterr().out  # fmt: skip
    (data / "ch1" / bible.CONFIRMED).unlink()
    (data / "ch1" / bible.DRAFT).write_text("[]", encoding="utf-8")
    export.export(data, store)
    assert not (hand / "scene-card.json").exists()
    assert f"{bible.DRAFT} does not parse" in capsys.readouterr().out


def test_the_export_writes_the_card_once_the_answers_are_confirmed(hand, data, store, client):
    reviewed(hand, store)
    draft(data / "ch1", SEEN_ENTS)
    for scene in ("ch1-s001", "ch1-s002", "ch1-s003"):
        assert _seen(client, scene, scene == "ch1-s002").status_code == 200
    export.export(data, store)
    assert not (hand / "scene-card.json").exists()  # answered, not confirmed
    from test_bible import _answer_all

    _answer_all(client)
    assert client.post(URL, json={"action": "confirm"}).status_code == 200
    export.export(data, store)
    assert (hand / "scene-card.json").exists()


def test_the_queue_says_who_and_what_to_do_in_two_lines(hand, data, store, client):
    reviewed(hand, store)
    draft(data / "ch1", NAMED)
    assert _seen(client, "ch1-s002", True).status_code == 200  # answered, not confirmed
    queue = client.get("/api/queue").text
    assert "Answer who is on screen in ch1-s003: Protagonist." in queue
    assert "Answered in ch1-s002, now press Confirm bible: Protagonist." in queue
    assert "char-01." not in queue and "/chapter/ch1/bible?open=ch1-s002" in queue


def test_the_pass2_page_links_the_name_and_says_to_confirm(hand, data, store, client):
    reviewed(hand, store)
    draft(data / "ch1", NAMED)
    page = client.get("/scene/ch1-s002/pass2").text
    assert (
        "Answer who is on screen in ch1-s002: <a href='/chapter/ch1/bible#char-01'>Protagonist</a>."
        in page
    )
    assert _seen(client, "ch1-s002", True).status_code == 200
    page = client.get("/scene/ch1-s002/pass2").text
    assert "now press Confirm bible: <a href='/chapter/ch1/bible#char-01'>Protagonist</a>." in page
    assert "Answer them" not in page


def test_the_pipeline_review_step_does_not_count_a_held_scene_and_says_which(hand, data, store):
    reviewed(hand, store)
    run = lambda: pipeline_state.facts(data, "ch1", store, Runner(data, env={}), lambda s: False)[
        "review"
    ]
    before = run()
    assert before.note is None and before.done >= 1
    draft(data / "ch1", NAMED)
    after = run()
    assert after.done == before.done - 1
    assert after.note == "On-screen answers still open in ch1-s001, ch1-s002, ch1-s003."


def test_only_the_chapters_own_scenes_are_asked_about(data, store):
    draft(data / "ch1", NAMED)  # the suggestions name s001, s002 and s003
    assert set(bible.open_by_scene(data / "ch1", "ch1", store, ["ch1-s001"])) == {"ch1-s001"}
