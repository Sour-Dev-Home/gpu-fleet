from fleet_review import bible, names, pass2review
from fleet_review.sources import CardDraft, canonical_sha, load_scenes
from fleet_review.state import build_queue, card_state, scene_views

CARD = {
    "time_of_day": "day",
    "setting": "s",
    "lighting": "l",
    "recurring_people": [],
    "recurring_objects": [],
}


def draft(scene="ch1-s002"):
    return CardDraft(scene, CARD, (12.0,), "card-v1/m", canonical_sha(CARD))


def confirm_both(store, scenes, name):
    s = next(x for x in scenes if x.scene == name)
    store.add(name, "border.start", "confirm", s.start, based_on=s.sha256)
    store.add(name, "border.end", "confirm", s.end, based_on=s.sha256)


def test_machine_values_and_neighbours(data, store):
    v = scene_views(load_scenes(data), store)["ch1-s002"]
    assert (v.start.value, v.start.origin, v.end.origin) == (10.0, "machine", "machine")
    assert (v.prev, v.next, v.reviewed, v.conflict) == ("ch1-s001", "ch1-s003", False, None)


def test_a_moved_end_pushes_the_next_proposed_start(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 32.2, based_on=scenes[1].sha256)
    views = scene_views(scenes, store)
    assert (views["ch1-s002"].end.value, views["ch1-s002"].end.origin) == (32.2, "corrected")
    assert (views["ch1-s003"].start.value, views["ch1-s003"].start.origin) == (32.2, "proposed")


def test_a_confirmed_neighbour_that_now_overlaps_is_a_conflict(data, store):
    scenes = load_scenes(data)
    confirm_both(store, scenes, "ch1-s003")
    store.add("ch1-s002", "border.end", "set", 32.2, based_on=scenes[1].sha256)
    views = scene_views(scenes, store)
    assert views["ch1-s003"].start.value == 30.0  # never moved silently
    assert "ch1-s002" in views["ch1-s003"].conflict
    q = build_queue(scenes, store, {})
    assert (q[0].scene, q[0].rank) == ("ch1-s003", 1) and q[0].reason.startswith("conflict")


def test_a_correction_on_changed_machine_output_is_stale_and_not_applied(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 32.2, based_on="an older segmenter run")
    v = scene_views(scenes, store)["ch1-s002"]
    assert v.end.stale and v.end.value == 30.0 and v.stale and not v.reviewed


def test_a_movie_is_queued_for_border_review(data, store):
    scenes = load_scenes(data)
    queued = {i.scene for i in build_queue(scenes, store, {}) if i.panel == "borders"}
    assert "ch1-s001" in queued  # ADR 0067: movies go through pass 2, so their borders are reviewed


def test_queue_order_and_reasons(data, store):
    scenes = load_scenes(data)
    q = build_queue(scenes, store, {})
    assert [i.scene for i in q] == ["ch1-s003", "ch1-s001", "ch1-s002"]
    assert "2 predicted cuts unmatched" in q[0].reason and q[2].reason == "not reviewed"


def test_a_neighbour_of_the_latest_correction_ranks_second(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 32.2, based_on=scenes[1].sha256)
    q = {i.scene: i for i in build_queue(scenes, store, {})}
    assert q["ch1-s003"].rank == 2  # the movie before it is a neighbour too
    assert q["ch1-s003"].reason == "neighbour changed: ch1-s002 border.end moved +2.2 s"


def _other_saves(store):
    # what a names, a bible and a pass 2 texts save log: none of them moves a border (final review M1)
    store.add(names.SCOPE, names.TARGET, "set", {"record": {}, "change": {}})
    store.add("ch1", bible.TARGET, "set", {})
    store.add("ch1-s002", pass2review.TEXTS, "set", {})


def test_a_names_bible_or_texts_save_does_not_hide_neighbour_changed(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 32.2, based_on=scenes[1].sha256)
    _other_saves(store)
    q = {i.scene: i for i in build_queue(scenes, store, {})}
    assert q["ch1-s003"].reason == "neighbour changed: ch1-s002 border.end moved +2.2 s"


def test_a_texts_save_does_not_invent_neighbour_changed(data, store):
    scenes = load_scenes(data)
    _other_saves(
        store
    )  # no border has moved; the texts save is on ch1-s002, whose neighbours are s001 and s003
    q = build_queue(scenes, store, {})
    assert not [i for i in q if i.reason.startswith("neighbour changed")]
    assert [i.scene for i in q] == [
        "ch1-s003",
        "ch1-s001",
        "ch1-s002",
    ]  # the order without any save


def test_a_reverted_border_row_still_counts_as_the_latest_border_change(data, store):
    scenes = load_scenes(data)
    c = store.add("ch1-s002", "border.end", "set", 32.2, based_on=scenes[1].sha256)
    store.revert(c.id)
    _other_saves(store)
    q = {i.scene: i for i in build_queue(scenes, store, {})}
    assert q["ch1-s003"].rank == 2 and "border.end revert" in q["ch1-s003"].reason


def test_latest_takes_a_literal_target_prefix(store):
    store.add(
        "ch1-s002", "border_x", "set", 1
    )  # "_" is a LIKE wildcard; the prefix is not a pattern
    assert store.latest(target_prefix="border.") is None
    b = store.add("ch1-s002", "border.end", "set", 1)
    store.add("names", "names", "set", {})
    assert store.latest(target_prefix="border.").id == b.id and store.latest().target == "names"


def test_a_stale_item_ranks_third(data, store):
    # The latest correction is s002's own, so s002 is not "a neighbour of the latest correction": stale applies.
    store.add("ch1-s002", "border.start", "set", 11.0, based_on="an older segmenter run")
    q = {i.scene: i for i in build_queue(load_scenes(data), store, {})}
    assert (q["ch1-s002"].rank, q["ch1-s002"].reason.split(":")[0]) == (3, "stale")


def test_a_neighbour_outranks_stale(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.start", "set", 11.0, based_on="an older segmenter run")
    store.add(
        "ch1-s003", "border.end", "confirm", 50.0, based_on=scenes[2].sha256
    )  # latest: s002's neighbour
    q = {i.scene: i for i in build_queue(scenes, store, {})}
    assert q["ch1-s002"].rank == 2


def test_reviewed_scenes_leave_the_queue(data, store):
    scenes = load_scenes(data)
    for name in ("ch1-s001", "ch1-s002", "ch1-s003"):
        confirm_both(store, scenes, name)
    assert build_queue(scenes, store, {}) == []


def test_a_card_waits_for_its_borders(data, store):
    scenes = load_scenes(data)
    drafts = {"ch1-s002": draft()}
    assert all(i.panel == "borders" for i in build_queue(scenes, store, drafts))
    confirm_both(store, scenes, "ch1-s002")
    cards = [i for i in build_queue(scenes, store, drafts) if i.panel == "card"]
    assert [(i.scene, i.rank, i.reason) for i in cards] == [("ch1-s002", 5, "card not reviewed")]


def test_card_state_stale_and_reviewed(data, store):
    scenes = load_scenes(data)
    confirm_both(store, scenes, "ch1-s002")
    view = scene_views(scenes, store)["ch1-s002"]
    edited = dict(CARD, setting="corrected")
    store.add("ch1-s002", "card", "set", edited, based_on=draft().sha256)
    cs = card_state(view, draft(), store)
    assert cs.card == edited and cs.reviewed and not cs.stale and not cs.blocked
    store.add("ch1-s002", "card", "set", edited, based_on="an older draft")
    cs = card_state(view, draft(), store)
    assert cs.stale and cs.card == CARD and not cs.reviewed
