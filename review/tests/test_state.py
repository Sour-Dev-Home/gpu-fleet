from fleet_review import bible, names, pass2review
from fleet_review.leftovers import Leftover
from fleet_review.sources import CardDraft, border_sha, canonical_sha, load_scenes
from fleet_review.state import (
    STAGES,
    QueueItem,
    build_queue,
    card_state,
    leftover_item,
    progress,
    scene_views,
)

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


def by_scene(q, panel="borders"):
    return {i.scene: i for i in q if i.panel == panel}


def key(panel, scene, url=""):
    return (panel, scene, url)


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
    assert "ch1-s002" in views["ch1-s003"].conflict  # the scene page's note keeps its own wording
    q = build_queue(scenes, store, {})
    assert (q[0].scene, q[0].stage, q[0].kind) == ("ch1-s003", 1, "conflict")
    assert q[0].reason == (
        "Two saves disagree: ch1-s002 now ends at 0:32, after this scene starts at 0:30."
    )


def test_a_conflict_with_the_next_scene(data, store):
    scenes = load_scenes(data)
    confirm_both(store, scenes, "ch1-s002")
    store.add("ch1-s003", "border.start", "set", 28.0, based_on=scenes[2].sha256)
    i = by_scene(build_queue(scenes, store, {}))["ch1-s002"]
    assert (i.stage, i.kind) == (1, "conflict")
    assert i.reason == (
        "Two saves disagree: ch1-s003 now starts at 0:28, before this scene ends at 0:30."
    )


def test_a_correction_on_changed_machine_output_is_stale_and_not_applied(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 32.2, based_on="an older segmenter run")
    v = scene_views(scenes, store)["ch1-s002"]
    assert v.end.stale and v.end.value == 30.0 and v.stale and not v.reviewed


def test_a_movie_is_queued_for_border_review(data, store):
    scenes = load_scenes(data)
    queued = {i.scene for i in build_queue(scenes, store, {}) if i.panel == "borders"}
    assert "ch1-s001" in queued  # ADR 0067: movies go through pass 2, so their borders are reviewed


def test_not_reviewed_and_low_confidence_sentences(data, store):
    q = by_scene(build_queue(load_scenes(data), store, {}))
    assert (q["ch1-s002"].stage, q["ch1-s002"].kind) == (2, "new")
    assert q["ch1-s002"].reason == "Nobody has checked these borders yet."
    assert (q["ch1-s003"].stage, q["ch1-s003"].kind) == (2, "low")
    assert q["ch1-s003"].reason == "The machine is unsure here: 2 predicted cuts unmatched."


def test_queue_order_is_chapter_order_without_any_save(data, store):
    q = build_queue(load_scenes(data), store, {})
    assert [i.scene for i in q] == ["ch1-s001", "ch1-s002", "ch1-s003"]
    assert {i.stage for i in q} == {2}


def test_a_neighbour_of_a_moved_border(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 32.2, based_on=scenes[1].sha256)
    q = by_scene(build_queue(scenes, store, {}))
    assert (q["ch1-s003"].stage, q["ch1-s003"].kind) == (2, "neighbour")
    assert q["ch1-s003"].reason == (
        "You moved ch1-s002's end by +2.2 s, so this start may need to follow."
    )
    # the movie before it is a neighbour too, but its end touches ch1-s002's start, which did not move
    assert q["ch1-s001"].kind == "neighbour"
    assert q["ch1-s001"].reason == (
        "You moved ch1-s002's end by +2.2 s; check that this scene still meets ch1-s002."
    )


def test_a_neighbour_of_a_confirmed_border(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.end", "confirm", 30.0, based_on=scenes[1].sha256)
    q = by_scene(build_queue(scenes, store, {}))
    i = q["ch1-s003"]
    assert (i.stage, i.kind) == (2, "neighbour")
    assert i.reason == "You confirmed ch1-s002's end, so this start may need to follow."
    assert q["ch1-s001"].reason == (
        "You confirmed ch1-s002's end; check that this scene still meets ch1-s002."
    )


def test_a_neighbour_of_a_start_move_follows_with_its_end(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s003", "border.start", "set", 28.0, based_on=scenes[2].sha256)
    i = by_scene(build_queue(scenes, store, {}))["ch1-s002"]
    assert i.reason == "You moved ch1-s003's start by -2.0 s, so this end may need to follow."
    # a start move on ch1-s002: ch1-s001 touches it, ch1-s003 is the far neighbour
    store.add("ch1-s002", "border.start", "set", 11.0, based_on=scenes[1].sha256)
    q = by_scene(build_queue(scenes, store, {}))
    assert q["ch1-s001"].reason == (
        "You moved ch1-s002's start by +1.0 s, so this end may need to follow."
    )
    assert q["ch1-s003"].reason == (
        "You moved ch1-s002's start by +1.0 s; check that this scene still meets ch1-s002."
    )


def _other_saves(store):
    # what a names, a bible and a pass 2 texts save log: none of them moves a border (final review M1)
    store.add(names.SCOPE, names.TARGET, "set", {"record": {}, "change": {}})
    store.add("ch1", bible.TARGET, "set", {})
    store.add("ch1-s002", pass2review.TEXTS, "set", {})


def test_a_names_bible_or_texts_save_does_not_hide_neighbour_changed(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 32.2, based_on=scenes[1].sha256)
    _other_saves(store)
    q = by_scene(build_queue(scenes, store, {}))
    assert q["ch1-s003"].reason == (
        "You moved ch1-s002's end by +2.2 s, so this start may need to follow."
    )


def test_a_texts_save_does_not_invent_neighbour_changed(data, store):
    scenes = load_scenes(data)
    _other_saves(store)  # no border has moved; the texts save is on ch1-s002
    q = build_queue(scenes, store, {})
    assert not [i for i in q if i.kind == "neighbour"]
    assert [i.kind for i in q] == ["new", "new", "low"]  # the queue without any save


def test_a_reverted_border_row_still_counts_as_the_latest_border_change(data, store):
    scenes = load_scenes(data)
    c = store.add("ch1-s002", "border.end", "set", 32.2, based_on=scenes[1].sha256)
    store.revert(c.id)
    _other_saves(store)
    q = by_scene(build_queue(scenes, store, {}))
    i = q["ch1-s003"]
    assert (i.stage, i.kind) == (2, "neighbour")
    assert i.reason == "You undid a change to ch1-s002's end, so this start may need to follow."
    assert q["ch1-s001"].reason == (
        "You undid a change to ch1-s002's end; check that this scene still meets ch1-s002."
    )


def test_latest_takes_a_literal_target_prefix(store):
    store.add(
        "ch1-s002", "border_x", "set", 1
    )  # "_" is a LIKE wildcard; the prefix is not a pattern
    assert store.latest(target_prefix="border.") is None
    b = store.add("ch1-s002", "border.end", "set", 1)
    store.add("names", "names", "set", {})
    assert store.latest(target_prefix="border.").id == b.id and store.latest().target == "names"


def test_a_stale_item(data, store):
    # The latest correction is s002's own, so s002 is not "a neighbour of the latest correction": stale applies.
    store.add("ch1-s002", "border.start", "set", 11.0, based_on="an older segmenter run")
    i = by_scene(build_queue(load_scenes(data), store, {}))["ch1-s002"]
    assert (i.stage, i.kind) == (2, "stale")
    assert i.reason == "The machine borders changed after you confirmed them; check them again."


def test_a_stale_leftover_scene(data, store):
    # R6: the leftover row was confirmed on another video, so its borders no longer match its derived hash
    entry = {"scene": "ch1-x001", "event": "", "kind": "leftover", "start": 25.0, "end": 30.0}
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=load_scenes(data)[1].sha256)
    value = {"chapter": "ch1", "start": 25.0, "end": 30.0, "as": "scene"}
    store.add("ch1-x001", "leftover", "set", value, based_on="an older video")
    for target, v in (("border.start", 25.0), ("border.end", 30.0)):
        store.add("ch1-x001", target, "confirm", v, based_on=border_sha(entry))
    i = by_scene(build_queue(load_scenes(data, store), store, {}))["ch1-x001"]
    assert (i.stage, i.kind) == (2, "stale")
    assert i.reason == "The video changed since this leftover was confirmed."


def test_a_leftover_scene_sits_between_its_neighbours_by_their_current_starts(data, store):
    # Task 10's walk: ch1-s003's machine start (30) is before the leftover scene's (31), but its start was moved to
    # 35, so the leftover scene sits between s002 and s003; ordered by machine start it followed s003 and the two
    # confirmed borders "disagreed"
    scenes = load_scenes(data)
    confirm_both(store, scenes, "ch1-s002")
    store.add("ch1-s003", "border.start", "set", 35.0, based_on=scenes[2].sha256)
    store.add("ch1-s003", "border.end", "confirm", 50.0, based_on=scenes[2].sha256)
    entry = {"scene": "ch1-x001", "event": "", "kind": "leftover", "start": 31.0, "end": 35.0}
    value = {"chapter": "ch1", "start": 31.0, "end": 35.0, "as": "scene"}
    store.add("ch1-x001", "leftover", "set", value, based_on=scenes[0].source_sha256)
    for target, v in (("border.start", 31.0), ("border.end", 35.0)):
        store.add("ch1-x001", target, "confirm", v, based_on=border_sha(entry))
    views = scene_views(load_scenes(data, store), store)
    assert (views["ch1-x001"].prev, views["ch1-x001"].next) == ("ch1-s002", "ch1-s003")
    assert (views["ch1-s002"].next, views["ch1-s003"].prev) == ("ch1-x001", "ch1-x001")
    assert [v.conflict for v in views.values()] == [None] * len(views)


def test_a_neighbour_outranks_stale(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s002", "border.start", "set", 11.0, based_on="an older segmenter run")
    store.add(
        "ch1-s003", "border.end", "confirm", 50.0, based_on=scenes[2].sha256
    )  # latest: s002's neighbour
    assert by_scene(build_queue(scenes, store, {}))["ch1-s002"].kind == "neighbour"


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
    assert [(i.scene, i.stage, i.kind, i.reason) for i in cards] == [
        ("ch1-s002", 5, "card", "The scene card draft is waiting for you.")
    ]


def test_a_stale_card(data, store):
    scenes = load_scenes(data)
    confirm_both(store, scenes, "ch1-s002")
    store.add("ch1-s002", "card", "set", CARD, based_on="an older draft")
    cards = [i for i in build_queue(scenes, store, {"ch1-s002": draft()}) if i.panel == "card"]
    assert [(i.stage, i.kind, i.reason) for i in cards] == [
        (5, "card", "The card draft changed after you reviewed it.")
    ]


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


def test_stage_names():
    assert STAGES == {1: "Disagree", 2: "Borders", 3: "Leftovers", 4: "Describe", 5: "Check"}


def test_a_leftover_item_after_a_scene():
    i = leftover_item(Leftover("ch1", 25.0, 30.0, "ch1-s002", "ch1-s003"), "ch1-s001")
    assert (i.scene, i.panel, i.stage, i.kind) == ("ch1-s002", "leftover", 3, "leftover")
    assert (i.reason, i.url) == (
        "5 s after ch1-s002 are in no scene.",
        "/leftover/ch1/25.000-30.000",
    )


def test_a_leftover_item_before_the_first_scene():
    i = leftover_item(Leftover("ch1", 0.0, 4.5, None, "ch1-s001"), "ch1-s001")
    assert (i.scene, i.reason) == ("ch1-s001", "4.5 s before ch1-s001 are in no scene.")


def test_a_not_run_item_is_stage_4(data, store):
    scenes = load_scenes(data)
    confirm_both(store, scenes, "ch1-s001")
    q = build_queue(scenes, store, {}, not_run=lambda s: [("run-pass1", "why")])
    (i,) = [i for i in q if i.panel == "run-pass1"]
    assert (i.scene, i.stage, i.kind, i.reason) == ("ch1-s001", 4, "not-run", "why")


def test_chapter_order_inside_a_stage(data, store):
    # a stale ch1-s001 and a low-confidence ch1-s003: chapter order, not the old rank (stale before low)
    store.add("ch1-s001", "border.start", "set", 1.0, based_on="an older segmenter run")
    q = build_queue(load_scenes(data), store, {})
    assert [(i.scene, i.kind) for i in q] == [
        ("ch1-s001", "stale"),
        ("ch1-s002", "neighbour"),
        ("ch1-s003", "low"),
    ]
    assert {i.stage for i in q} == {2}


def test_items_given_out_of_order_sort_in_chapter_order(data, store):
    # leftovers and check items arrive per chapter or per source, not in scene order
    late = leftover_item(Leftover("ch1", 50.0, 55.0, "ch1-s003", None), "ch1-s001")
    early = leftover_item(Leftover("ch1", 10.0, 12.0, "ch1-s001", "ch1-s002"), "ch1-s001")
    q = build_queue(load_scenes(data), store, {}, leftover_items=[late, early])
    assert [i.scene for i in q if i.panel == "leftover"] == ["ch1-s001", "ch1-s003"]


def test_after_a_border_save_the_next_scene_is_first(data, store):
    scenes = load_scenes(data)
    store.add("ch1-s001", "border.start", "confirm", 0.0, based_on=scenes[0].sha256)
    store.add("ch1-s001", "border.end", "set", 9.0, based_on=scenes[0].sha256)
    q = build_queue(scenes, store, {})
    assert "ch1-s001" not in {i.scene for i in q}
    assert (q[0].scene, q[0].stage, q[0].kind) == ("ch1-s002", 2, "neighbour")
    assert q[0].reason == "You moved ch1-s001's end by -1.0 s, so this start may need to follow."


def _lo(before="ch1-s001"):
    return leftover_item(Leftover("ch1", 50.0, 55.0, before, None), "ch1-s001")


def test_a_leftover_after_every_border_item(data, store):
    q = build_queue(load_scenes(data), store, {}, leftover_items=[_lo()])
    assert [i.panel for i in q] == ["borders", "borders", "borders", "leftover"]


def test_not_run_after_every_leftover(data, store):
    scenes = load_scenes(data)
    confirm_both(store, scenes, "ch1-s001")
    q = build_queue(
        scenes,
        store,
        {},
        not_run=lambda s: [("run-pass1", "why")],
        leftover_items=[_lo("ch1-s003")],
    )
    assert [(i.panel, i.scene) for i in q] == [
        ("borders", "ch1-s002"),
        ("borders", "ch1-s003"),
        ("leftover", "ch1-s003"),
        ("run-pass1", "ch1-s001"),
    ]


def test_check_items_last_in_panel_order(data, store):
    scenes = load_scenes(data)
    confirm_both(store, scenes, "ch1-s001")
    more = [
        QueueItem("ch1-s001", "pass2", 5, "p", url="/scene/ch1-s001/pass2", kind="pass2"),
        QueueItem("ch1-s001", "bible", 5, "b", url="/chapter/ch1/bible", kind="bible"),
        QueueItem("ch1-s001", "names", 5, "n", url="/names", kind="names"),
    ]
    q = build_queue(
        scenes,
        store,
        {"ch1-s001": draft("ch1-s001")},
        more=more,
        not_run=lambda s: [("run-pass1", "why")],
    )
    assert [i.panel for i in q] == [
        "borders",
        "borders",
        "run-pass1",
        "card",
        "names",
        "bible",
        "pass2",
    ]


def test_a_skipped_item_is_last_in_its_stage_only(data, store):
    q = build_queue(
        load_scenes(data),
        store,
        {},
        leftover_items=[_lo("ch1-s001")],
        skips={key("borders", "ch1-s001"): 2},
    )
    assert [(i.panel, i.scene, i.skipped) for i in q] == [
        ("borders", "ch1-s002", False),
        ("borders", "ch1-s003", False),
        ("borders", "ch1-s001", True),
        ("leftover", "ch1-s001", False),
    ]


def test_a_skip_ends_when_the_item_changes_stage(data, store):
    scenes = load_scenes(data)
    confirm_both(store, scenes, "ch1-s003")
    store.add("ch1-s002", "border.end", "set", 32.2, based_on=scenes[1].sha256)
    q = build_queue(scenes, store, {}, skips={key("borders", "ch1-s003"): 2})
    assert (q[0].scene, q[0].stage, q[0].skipped) == ("ch1-s003", 1, False)


def test_oldest_skip_first(data, store):
    skips = {key("borders", "ch1-s002"): 2, key("borders", "ch1-s001"): 2}
    q = build_queue(load_scenes(data), store, {}, skips=skips)
    assert [i.scene for i in q] == ["ch1-s003", "ch1-s002", "ch1-s001"]


def test_file_problems_are_stage_0(data, store):
    problem = QueueItem(
        "ch1-s003", "bible", 0, "Can't read: x", url="/chapter/ch1/bible", kind="problem"
    )
    q = build_queue(load_scenes(data), store, {}, more=[problem])
    assert q[0] == problem


CHAPTER_OF = {"ch1-s001": "ch1", "ch1-s002": "ch1", "d2-s001": "d2"}


def test_progress_counts_open_items_of_the_chapter():
    items = [
        QueueItem("ch1-s001", "bible", 0, "Can't read: x", kind="problem"),  # a note, not a card
        QueueItem("ch1-s001", "borders", 2, "a", kind="new"),
        QueueItem("ch1-s002", "borders", 1, "b", kind="conflict"),
        QueueItem("ch1-s002", "leftover", 3, "c", kind="leftover"),
        QueueItem("d2-s001", "borders", 2, "d", kind="new"),  # another chapter
    ]
    p = progress(items, CHAPTER_OF, "ch1", {2: 3, 5: 1})
    assert (p.done, p.total) == (4, 7)
    assert p.stage_open == {1: 1, 2: 1, 3: 1, 4: 0, 5: 0}
    assert p.stage_done == {1: 0, 2: 3, 3: 0, 4: 0, 5: 1}
    assert p.done + sum(p.stage_open.values()) == p.total


def test_two_scenes_whose_corrected_starts_swap_still_meet_their_conflict(data, store):
    # fix wave 6: neighbours by current start. ch1-s003 now starts before ch1-s002 (12 < 15) and its corrected end
    # (20, the older row) overlaps ch1-s002's corrected start: by machine order the two were never neighbours there
    scenes = load_scenes(data)
    store.add("ch1-s003", "border.start", "set", 12.0, based_on=scenes[2].sha256)
    store.add("ch1-s003", "border.end", "set", 20.0, based_on=scenes[2].sha256)
    store.add("ch1-s002", "border.start", "set", 15.0, based_on=scenes[1].sha256)
    views = scene_views(scenes, store)
    assert (views["ch1-s003"].next, views["ch1-s002"].prev) == ("ch1-s002", "ch1-s003")
    assert "ch1-s002" in views["ch1-s003"].conflict  # the older correction is flagged
    assert views["ch1-s002"].conflict is None
    i = by_scene(build_queue(scenes, store, {}))["ch1-s003"]
    assert (i.stage, i.kind) == (1, "conflict")


def test_queue_order_inside_a_stage_follows_the_current_starts(data, store):
    # fix wave 10: build_queue orders by where scenes start now, as scene_views does; ch1-s003's start moved to 5
    scenes = load_scenes(data)
    store.add("ch1-s003", "border.start", "set", 5.0, based_on=scenes[2].sha256)
    q = build_queue(scenes, store, {})
    assert [i.scene for i in q if i.stage == 2] == ["ch1-s001", "ch1-s003", "ch1-s002"]
