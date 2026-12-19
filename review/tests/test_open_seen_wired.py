"""ADR 0116, wired: an open on-screen suggestion shows in the queue, the pass 2 page and the pipeline, and stops the
export of its scene. Invented text only."""

import hashlib

from fleet_review import bible, export, pass2review, pass2rules
from test_bible import ORDER, URL, client, draft  # noqa: F401  (client: fixture)
from test_bible_seen import SEEN_ENTS, _seen
from test_hand_made import ENTRIES, hand  # noqa: F401  (hand: fixture)


def reviewed(hand_dir, store):
    sha = hashlib.sha256((hand_dir / "pass2.json").read_bytes()).hexdigest()
    texts = {"entries": [
        {"id": e["id"], "brief": e["brief"], "full": e["full"]}
        | ({"importance": e["importance"]} if e["type"] in pass2rules.PROPOSES else {})
        for e in ENTRIES
    ]}  # fmt: skip
    store.add("ch1-s002", pass2review.TEXTS, "confirm", texts, based_on=sha)


def test_a_stale_answer_is_open_in_the_chapter_view(data, store):
    draft(data / "ch1", SEEN_ENTS)
    sha = bible.bible_state(data / "ch1", "ch1", store, ORDER).draft_sha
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
    assert got["ch1-s003"] == [("char-01", bible.UNANSWERED)]
    assert got["ch1-s002"] == [
        ("char-01", bible.UNCONFIRMED)
    ]  # answered, bible.json not written yet


def test_export_refuses_a_scene_with_an_open_answer_and_names_the_person(hand, data, store, capsys):  # noqa: F811
    reviewed(hand, store)
    draft(data / "ch1", SEEN_ENTS)
    export.export(data, store)
    assert not (hand / "scene-card.json").exists()
    out = capsys.readouterr().out
    assert (
        "ch1-s002: scene card refused: " in out
        and "char-01" in out
        and "/chapter/ch1/bible#char-01" in out
    )


def test_export_writes_the_card_once_the_answers_are_confirmed(hand, data, store, client):  # noqa: F811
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


def test_the_queue_pass2_page_and_pipeline_say_so(hand, data, store, client):  # noqa: F811
    reviewed(hand, store)
    draft(data / "ch1", SEEN_ENTS)
    queue = client.get("/api/queue").text
    assert (
        "On-screen answers still open for char-01." in queue
        and "/chapter/ch1/bible#char-01" in queue
    )
    page = client.get("/scene/ch1-s002/pass2").text
    assert "On-screen answers still open" in page and "/chapter/ch1/bible#char-01" in page
    card = export._scene_card_for(data, "ch1-s002", store, {"ch1-s002": "x"})
    assert card == "x"
