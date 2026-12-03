from fleet_review.pages import history_page, queue_page, scene_page, window
from fleet_review.sources import load_scenes
from fleet_review.state import QueueItem, scene_views


def test_queue_page_lists_items_with_reasons():
    html = queue_page([QueueItem("ch1-s003", "borders", 4, "low confidence: <odd>")])
    assert "href='/scene/ch1-s003#borders'" in html and "low confidence: &lt;odd&gt;" in html
    assert "href='/next'" in html
    assert "Nothing to review" in queue_page([])


def test_window_is_30_s_or_50_s_and_never_negative(data, store):
    v = scene_views(load_scenes(data), store)["ch1-s002"]
    assert window(v, False) == (0.0, 60.0)
    assert window(v, True) == (0.0, 80.0)


def test_window_is_anchored_on_the_machine_borders(data, store):
    # A saved border must look moved: the window stays put when borders move inward,
    # and grows only to keep a border moved outward on the slider.
    sha = load_scenes(data)[1].sha256
    store.add("ch1-s002", "border.start", "set", 12.0, based_on=sha)
    store.add("ch1-s002", "border.end", "set", 28.0, based_on=sha)
    assert window(scene_views(load_scenes(data), store)["ch1-s002"], False) == (0.0, 60.0)
    store.add("ch1-s002", "border.end", "set", 45.0, based_on=sha)
    assert window(scene_views(load_scenes(data), store)["ch1-s002"], False) == (0.0, 75.0)


def test_scene_page_carries_the_slider_data(data, store):
    v = scene_views(load_scenes(data), store)["ch1-s002"]
    html = scene_page(v, None, False)
    for needle in [
        "data-scene='ch1-s002'",
        "data-start='10.000'",
        "data-end='30.000'",
        "data-from='0.000'",
        "data-to='60.000'",
        "15.0",
        "Wp__",
        "/static/review.js",
        "Looks right",
        "Save",
        "Skip",
    ]:
        assert needle in html, needle


def test_scene_page_offers_set_border_to_video_time(data, store):
    # `,`/`.` step the video; `[`/`]` (or these buttons) set a border to the video's time.
    v = scene_views(load_scenes(data), store)["ch1-s002"]
    html = scene_page(v, None, False)
    for needle in [
        "data-set=start",
        "data-set=end",
        "Set start here",
        "Set end here",
        "id=playhead",
        "data-goto=start",
        "data-goto=end",
        "Go to saved start",
        "Go to saved end",
    ]:
        assert needle in html, needle


def test_history_page_escapes_and_offers_revert(store):
    c = store.add("ch1-s002", "border.end", "set", 41.5, reason="<b>early</b>")
    html = history_page("ch1-s002", [c])
    assert "&lt;b&gt;early&lt;/b&gt;" in html and f"data-revert='{c.id}'" in html


def test_history_offers_revert_only_on_what_is_in_effect(store):
    # Acceptance, 2026-12-03: oldest-first rows with a Revert on each led to reverting the import's
    # confirm instead of the maintainer's set. Newest first; Revert only where a row is in effect.
    old = store.add("ch1-s001", "border.start", "confirm", 273.0, producer="manifest")
    new = store.add("ch1-s001", "border.start", "set", 274.043)
    end = store.add("ch1-s001", "border.end", "set", 436.013)
    undo = store.revert(old.id)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert html.index(f">{undo.id}<") < html.index(f">{old.id}<"), "newest first"
    assert f"data-revert='{new.id}'" in html and f"data-revert='{end.id}'" in html
    assert f"data-revert='{old.id}'" not in html and f"data-revert='{undo.id}'" not in html
    assert f"reverted by #{undo.id}" in html
    assert html.count("in effect") == 2
