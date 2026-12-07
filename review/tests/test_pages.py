import pytest
from fleet_review.pages import chapter_page, history_page, queue_page, scene_page, window
from fleet_review.sources import load_scenes
from fleet_review.state import QueueItem, scene_views


@pytest.mark.parametrize("first", ["listen", "pages", "bible", "cli", "names", "namecands"])
def test_every_module_imports_first_in_a_fresh_interpreter(first):
    # an import cycle (pages -> bible -> listen -> ... -> pages) only shows when that module is imported first, as
    # `fleet-review demo` does; the test session's own import order hid one (listen-check found it)
    import subprocess
    import sys

    r = subprocess.run(
        [sys.executable, "-c", f"import fleet_review.{first}"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr[-400:]


def test_queue_page_lists_items_with_reasons():
    html = queue_page([QueueItem("ch1-s003", "borders", 4, "low confidence: <odd>")], {})
    assert "href='/scene/ch1-s003#borders'" in html and "low confidence: &lt;odd&gt;" in html
    assert "href='/next'" in html


@pytest.mark.parametrize("items", [[QueueItem("ch1-s003", "borders", 4, "why")], []])
def test_the_queue_always_links_the_names_page(items):
    # the names page is game-wide: without this link it was reachable only while the queue had a names item
    html = queue_page(items, {})
    assert "<a class=btn href='/names'>Names</a>" in html


@pytest.mark.parametrize(
    ("todo", "label"), [(3, "Names &middot; 3 to decide"), (1, "Names &middot; 1 to decide")]
)
def test_the_names_link_counts_what_waits_for_a_decision(todo, label):
    html = queue_page([], {}, names_todo=todo)
    assert f"<a class=btn href='/names'>{label}</a>" in html


@pytest.mark.parametrize("todo", [0, None])
def test_the_names_link_has_no_count_when_nothing_waits_or_it_is_unknown(todo):
    html = queue_page([], {}, names_todo=todo)
    assert "<a class=btn href='/names'>Names</a>" in html and "to decide" not in html


@pytest.mark.parametrize(
    ("stage", "word", "pill"),
    [(1, "conflict", "bad"), (2, "neighbour", "todo"), (2, "stale", "stale"), (2, "low", "todo"),
     (2, "new", "todo"), (3, "leftover", "todo"), (4, "not-run", "todo"), (5, "card", "todo")],
)  # fmt: skip
def test_queue_reasons_get_a_pill_per_stage(stage, word, pill):
    # final review M5: the frame's pills, not a second badge set; until the card page (ADR 0092) Disagree is red and
    # stale borders their own kind, everything else work waiting. The item's kind stays on the pill for the checks.
    html = queue_page([QueueItem("ch1-s003", "borders", stage, "why", kind=word)], {})
    assert f"<span class='pill {pill}' data-kind={word}>why</span>" in html


def test_empty_queue_lists_every_scene_with_its_status_and_a_link(data, store):
    # Acceptance, 2026-12-03: with nothing queued, the maintainer had to type a scene's address.
    sha = load_scenes(data)[1].sha256
    store.add("ch1-s002", "border.start", "confirm", 10.0, based_on=sha)
    store.add("ch1-s002", "border.end", "confirm", 30.0, based_on=sha)
    views = scene_views(load_scenes(data), store)
    html = queue_page([], views)
    assert "All caught up" in html
    for name in views:
        assert f"href='/scene/{name}'" in html, name
    assert "confirmed" in html and "not reviewed" in html


def test_history_is_grouped_by_border_newest_first_in_each(store):
    # The maintainer's pick (2026-12-03): one section per border, the row in effect on top.
    s1 = store.add("ch1-s001", "border.start", "confirm", 273.0)
    e1 = store.add("ch1-s001", "border.end", "confirm", 436.0)
    s2 = store.add("ch1-s001", "border.start", "set", 274.043)
    e2 = store.add("ch1-s001", "border.end", "set", 436.013)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    pos = {c.id: html.index(f">#{c.id}<") for c in (s1, e1, s2, e2)}
    assert html.index("<h2>Start</h2>") < pos[s2.id] < pos[s1.id] < html.index("<h2>End</h2>")
    assert html.index("<h2>End</h2>") < pos[e2.id] < pos[e1.id]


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


def test_disabled_save_borders_states_its_reason_linked(data, store):
    # rule 3 (ADR 0091): review.js keeps the line in step ("Fix the end first" while the border is invalid)
    html = scene_page(scene_views(load_scenes(data), store)["ch1-s002"], None, False)
    assert (
        "<button id=save class=btn disabled aria-describedby=save-why>Save borders</button>"
        "<span id=save-why class=reason>No border moved</span>"
    ) in html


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


def test_borders_page_has_one_primary_and_the_keys_in_the_rail(data, store):
    view = scene_views(load_scenes(data), store)["ch1-s002"]
    html = scene_page(view, None, widen=False)
    assert html.count("class='btn p'") == 1 and "id=confirm class='btn p'" in html
    rail = html[html.index("class=rail") :]
    assert "<kbd>S</kbd>" in rail and "<kbd>E</kbd>" in rail and "id=listen-btn" in rail


def test_borders_header_has_origin_and_confidence_and_history_has_a_count(data, store):
    view = scene_views(load_scenes(data), store)["ch1-s002"]
    head = scene_page(view, None, False)
    head = head[: head.index("class=cols") if "class=cols" in head else head.index("class='cols")]
    assert "start from" in head and "confidence" in head
    assert ">History (0 saves)</a>" in scene_page(view, None, False)
    assert ">History (1 save)</a>" in scene_page(view, None, False, saves=1)
    assert ">History (3 saves)</a>" in scene_page(view, None, False, saves=3)


def test_history_page_escapes_and_offers_revert(store):
    c = store.add("ch1-s002", "border.end", "set", 41.5, reason="<b>early</b>")
    html = history_page("ch1-s002", [c])
    assert "&lt;b&gt;early&lt;/b&gt;" in html and f"data-revert='{c.id}'" in html


def test_history_shortens_long_values_without_breaking_an_entity(store):
    c = store.add("ch1-s002", "card", "set", "&" * 300)
    html = history_page("ch1-s002", [c])
    assert "&amp</td>" not in html and "&am</td>" not in html and "&a</td>" not in html


def test_history_offers_revert_only_on_what_is_in_effect(store):
    # Acceptance, 2026-12-03: oldest-first rows with a Revert on each led to reverting the import's
    # confirm instead of the maintainer's set. Newest first; Revert only where a row is in effect.
    old = store.add("ch1-s001", "border.start", "confirm", 273.0, producer="manifest")
    new = store.add("ch1-s001", "border.start", "set", 274.043)
    end = store.add("ch1-s001", "border.end", "set", 436.013)
    undo = store.revert(old.id)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert html.index(f">#{undo.id}<") < html.index(f">#{old.id}<"), "newest first"
    assert f"data-revert='{new.id}'" in html and f"data-revert='{end.id}'" in html
    assert f"data-revert='{old.id}'" not in html and f"data-revert='{undo.id}'" not in html
    assert f"reverted by #{undo.id}" in html
    assert html.count("in effect") == 2


_SUM = {"total": 2, "done": 1, "to_review": 1, "problems": 0, "next": "ch1-s002"}
_SC = [
    {"scene": "ch1-s001", "state": "done", "end": 40.0},
    {"scene": "ch1-s002", "state": "new", "end": 90.0},
]


def test_disabled_whole_chapter_states_its_reason_linked():
    # rule 3 (ADR 0091): a disabled control has a visible reason beside it, named by aria-describedby
    html = chapter_page("ch1", has_table=False, summary=_SUM, scenes=_SC)
    assert (
        "<button id=whole disabled aria-describedby=whole-why>Whole chapter</button>"
        "<span id=whole-why class=reason>Not zoomed</span>"
    ) in html


def test_chapter_page_carries_its_rows_and_scripts():
    html = chapter_page("ch1", has_table=False, summary=_SUM, scenes=_SC)
    for needle in [
        "data-chapter='ch1'",
        "data-table='0'",
        "id=strip",
        "id=zoom-band",
        "id=acceptance",
        "At the run (frames moved from your confirmed borders)",
        "id=alignment",
        "tabindex=0",
        "id=panel",
        "id=p-script",
        "id=p-heard",
        "id=p-frame",
        "Open scene at this moment",
        "Whole chapter",
        "/static/review.js?v=",
        "/static/chapter.js?v=",
    ]:
        assert needle in html, needle
    assert "data-table='1'" in chapter_page("ch1", has_table=True, summary=_SUM, scenes=_SC)


def test_chapter_page_escapes_the_chapter_id():
    html = chapter_page("<b>", has_table=False, summary=_SUM, scenes=_SC)
    assert "<b>" not in html and "&lt;b&gt;" in html


def test_queue_page_links_each_chapter():
    html = queue_page([], {}, ["ch1", "ch2"])
    assert "href='/chapter/ch1'" in html and "href='/chapter/ch2'" in html


@pytest.mark.parametrize(("at", "want"), [(12.5, "12.500"), (-5.0, "0.000"), (999.0, "60.000")])
def test_scene_page_opens_at_a_moment_clamped_into_the_window(data, store, at, want):
    v = scene_views(load_scenes(data), store)["ch1-s002"]  # window 0-60 s
    assert f"data-at='{want}'" in scene_page(v, None, False, at)


def test_scene_page_without_at_has_no_moment(data, store):
    v = scene_views(load_scenes(data), store)["ch1-s002"]
    assert "data-at" not in scene_page(v, None, False)


def test_chapter_js_sets_text_safely_and_shares_the_thresholds():
    import re
    from pathlib import Path

    from fleet_review.chapter import BAND
    from fleet_review.pages import asset

    js = asset("chapter.js").decode("utf-8")
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert sink not in js, sink  # every string goes in with textContent
    align = Path(__file__).parents[2] / "segmenter" / "src" / "fleet_segment" / "align.py"
    good = re.search(r"^GOOD = ([\d.]+)", align.read_text(encoding="utf-8"), re.MULTILINE).group(1)
    assert re.search(r"^const GOOD = ([\d.]+);", js, re.MULTILINE).group(1) == good
    assert int(re.search(r"^const BAND = (\d+);", js, re.MULTILINE).group(1)) == BAND


def _view(data, store, scene="ch1-s002"):
    from fleet_review.sources import load_scenes
    from fleet_review.state import scene_views

    return scene_views(load_scenes(data), store)[scene]


LISTEN_IDS = (
    "listen", "notes", "video", "clock", "box", "strip-title", "strip-mode", "strip", "close-note",
    "unplaced-title", "unplaced", "speech-log", "pace-recorded", "pace-wait", "pacing-note", "no-voices", "voice",
    "rate", "rate-value", "rate-out", "save-rate", "switches", "t-slider", "t-out", "t-note", "t-new", "save-t",
    "copy-settings", "run-pass2", "run-pass2-why", "settings-text", "entries-body", "said",
)  # fmt: skip


def test_listen_page_waits_at_boxes_by_default_and_notes_the_unverified_hold(data, store):
    from fleet_review import pages

    html = pages.listen_page(_view(data, store))
    assert "id=pace-wait value=wait checked>" in html
    assert "id=pace-recorded value=recorded checked>" not in html
    assert "id=pace-recorded value=recorded>" in html
    assert "#1413" in html and "PressWait" in html and "unverified" in html
    assert pages.PRESSWAIT_NOTE in html


def test_listen_saves_name_their_visible_reasons(data, store):
    # rule 3 (ADR 0091): #rate-out ("Not measured yet ...") and #t-new (why the T preview cannot run) are the reasons
    from fleet_review import pages

    html = pages.listen_page(_view(data, store))
    assert (
        "<button id=save-rate disabled aria-describedby=rate-out>Save speech rate</button>" in html
    )
    # listen-panel.js links #t-new and #no-voices only while their button is disabled (an enabled Save T would be
    # described by what it will do; #no-voices is hidden while voices exist), so the markup carries neither
    assert "<button id=save-t>Save T</button>" in html
    assert "no-voices'" not in html.split("id=save-rate")[1].split("</button>")[0]


def test_listen_page_carries_the_room(data, store):
    from fleet_review import pages

    html = pages.listen_page(_view(data, store))
    assert "src='/media/ch1-s002/preview?from=10.000&to=30.000'" in html, (
        "the clip is the scene, start to end"
    )
    for name in LISTEN_IDS:
        assert f"id={name} " in html or f"id={name}>" in html, name
    assert (
        "data-scene='ch1-s002' data-kind='evt' data-start='10.000' data-clip-start='10.000' "
        "data-end='30.000'" in html
    )
    assert "<div id=said class=sr-only aria-live=polite></div>" in html
    assert "<button id=run-pass2 disabled aria-describedby=run-pass2-why>" in html
    for text in (pages.RUN_PASS2_WHY, pages.CLOSE_NOTE, pages.NO_VOICES, pages.T_NOTE):
        assert text in html
    assert "in-engine scene" in html and "pass2join.js" in html


def test_listen_page_cuts_the_clip_from_the_snapped_start(data, store):
    # ADR 0056: the preview's t=0 is the start floored to the 0.5 s grid, as on the scene page.
    from fleet_review import pages

    sha = load_scenes(data)[1].sha256
    store.add("ch1-s002", "border.start", "set", 10.3, based_on=sha)
    html = pages.listen_page(_view(data, store))
    assert "src='/media/ch1-s002/preview?from=10.000&to=30.000'" in html
    assert "data-start='10.300' data-clip-start='10.000' data-end='30.000'" in html


def test_listen_page_escapes_the_scene(data, store):
    from dataclasses import replace

    from fleet_review import pages

    view = _view(data, store)
    view = replace(view, borders=replace(view.borders, scene="a'b<c", event="e<1>"))
    html = pages.listen_page(view)
    assert "a'b<c" not in html and "a&#x27;b&lt;c" in html and "e&lt;1&gt;" in html


def test_the_scene_page_and_the_chapter_panel_link_the_room(data, store):
    from fleet_review import pages
    from fleet_review.pages import asset

    assert "href='/scene/ch1-s002/listen'" in pages.scene_page(_view(data, store), None, False)
    assert "id=p-listen" in pages.chapter_page("ch1", False, _SUM, _SC)
    js = asset("chapter.js").decode("utf-8")
    assert 'getElementById("p-listen").href = `/scene/${encodeURIComponent(l.scene)}/listen`' in js


def test_scene_page_has_a_listen_button_by_the_title_and_a_hidden_hint(data, store):
    from fleet_review import pages

    html = pages.scene_page(_view(data, store), None, False)
    btn = html.index("id=listen-btn")
    assert "href='/scene/ch1-s002/listen'" in html[btn - 80 : btn + 120]
    assert btn > html.index("class=rail")  # ADR 0083: a plain link under "This scene" in the rail
    assert (
        "id=listen-hint" in html
        and "href='/scene/ch1-s002/listen'" in html.split("id=listen-hint")[1]
    )
    assert "F and A work in the listening room" in html


def test_review_js_shows_the_hint_on_f_and_a_but_not_while_typing():
    from fleet_review.pages import asset

    js = asset("review.js").decode("utf-8")
    assert "listen-hint" in js and '"f"' in js and '"a"' in js and "typing" in js


def test_queue_and_table_rows_have_a_listen_link(data, store):
    views = scene_views(load_scenes(data), store)
    html = queue_page([QueueItem("ch1-s002", "borders", 4, "why")], views)
    assert html.count("href='/scene/ch1-s002/listen'") == 2  # the queue row and the table row
    assert "aria-label='Listen to ch1-s002'" in html


def test_chapter_page_lists_every_scene_with_a_listen_link():
    from fleet_review.pages import asset

    assert "id=scene-list" in chapter_page("ch1", False, _SUM, _SC)
    js = asset("chapter.js").decode("utf-8")
    assert "scene-list" in js and "/listen`" in js and "Listen to ${" in js


def test_listen_page_links_back_to_review(data, store):
    from fleet_review import pages

    html = pages.listen_page(_view(data, store))
    assert "id=back-review" in html and "&larr; Review" in html
    assert html.index("id=back-review") < html.index("class=stage")
    assert "href='/scene/ch1-s002'" in html[html.index("id=back-review") - 40 :][:120]


def test_listen_scripts_set_text_safely_and_are_served():
    from fleet_review import pages

    assert pages.LISTEN_SCRIPTS == (
        "pass2join.js",
        "listen-plan.js",
        "listen.js",
        "listen-strip.js",
        "listen-panel.js",
    )
    for name in pages.LISTEN_SCRIPTS:
        assert name in pages.assets(), name
        js = pages.asset(name).decode("utf-8")
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert sink not in js, (name, sink)


def test_names_scripts_set_text_safely_and_are_served():
    # the route's error sentences echo what was sent (a 404 names the speaker): they reach the page as text only
    from fleet_review import pages

    for name in ("names-plan.js", "names.js"):
        assert name in pages.assets(), name
        js = pages.asset(name).decode("utf-8")
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert sink not in js, (name, sink)


def test_names_js_owns_the_scroll_after_a_reload():
    # review M2: the browser's own scroll restoration would override the reopened row's scrollIntoView. A source pin
    # until Task 8's browser check drives the page.
    from fleet_review import pages

    js = pages.asset("names.js").decode("utf-8")
    assert 'history.scrollRestoration = "manual"' in js and "P.onLoad(" in js and "P.hashId(" in js


def test_an_open_names_row_that_needs_work_has_the_accent_rule():
    # the frame's card rule (ADR 0083): ink when saved, accent when the card needs work; the mockup's .card.is-todo
    import re

    from fleet_review import pages

    css = pages.asset("review.css").decode("utf-8")
    rule = re.search(
        r"([^{}]*)\{\s*border-top-color: var\(--accent\);\s*\}", css.split("the names page")[1]
    )
    assert rule is not None
    sel = rule.group(1)
    assert ".nrow.open[data-group='card']" in sel


def test_names_page_without_a_record_still_renders_in_the_frame():
    from fleet_review import pages

    html = pages.names_page({"migrated": False, "has_table": True})
    assert "class=phead" in html and "not migrated" in html and "names-migrate" in html
    assert "btn p" not in html


def test_every_script_in_static_is_served():
    # bible.js and pass2.js once shipped unlisted: their pages loaded with dead buttons and no error
    from fleet_review import pages

    on_disk = {f.name for f in pages._STATIC.iterdir() if f.name.endswith(".js")}
    assert on_disk - set(pages.assets()) == set()


def test_chapter_summary_counts_and_picks_the_next_scene():
    from fleet_review.pages import chapter_summary

    s = chapter_summary(
        [
            {"scene": "a", "state": "done"},
            {"scene": "b", "state": "conflict"},
            {"scene": "c", "state": "new"},
            {"scene": "d", "state": "muted"},
        ]
    )
    assert s == {"total": 4, "done": 1, "to_review": 1, "problems": 1, "next": "b"}


def test_chapter_summary_with_everything_confirmed_has_no_next():
    from fleet_review.pages import chapter_page, chapter_summary

    done = [{"scene": "a", "state": "done"}]
    s = chapter_summary(done)
    html = chapter_page("d1", True, s, done)
    assert s["next"] is None and "Every scene is confirmed" in html and "disabled" in html
    assert "all confirmed" in html


def test_chapter_page_header_primary_and_rail_todo():
    from fleet_review.pages import chapter_page, chapter_summary

    scenes = [
        {"scene": "a", "state": "done"},
        {"scene": "b", "state": "conflict"},
        {"scene": "c", "state": "stale"},
    ]
    html = chapter_page("d1", True, chapter_summary(scenes), scenes)
    assert "2 to review" in html and "3 scenes · 1 confirmed · 1 with a problem" in html
    assert "<a class='btn p' href='/scene/b'>Review b →</a>" in html
    assert "href='/chapter/d1/bible'" in html and "id=alignment-keys" in html
    assert "Scenes in order" in html


def test_rail_todo_lists_conflicts_before_to_review_scenes():
    import re

    from fleet_review.pages import chapter_page, chapter_summary

    # "a" (stale) comes first in story order, "z" (conflict) last: the rail must still put z first
    scenes = [
        {"scene": "a", "state": "stale"},
        {"scene": "m", "state": "done"},
        {"scene": "z", "state": "conflict"},
    ]
    html = chapter_page("d1", True, chapter_summary(scenes), scenes)
    todo = html[html.index("<ul class=todo>") : html.index("</ul>", html.index("<ul class=todo>"))]
    assert re.findall(r"href='/scene/(\w+)'", todo) == ["z", "a"]


def test_rail_links_are_url_encoded_and_the_kicker_has_the_footage_length():
    from fleet_review.pages import chapter_page, chapter_summary

    scenes = [{"scene": "a b", "state": "new", "end": 172.0}]
    html = chapter_page("d1", True, chapter_summary(scenes), scenes)
    todo = html[html.index("<ul class=todo>") :]
    assert "href='/scene/a%20b'" in todo
    assert "Chapter d1 · 2:52 of footage" in html
    assert "Whole chapter</a>" in html


class _Agree:
    n, recall, kappa, trusted = 4, 0.9, 0.8, True


def test_queue_has_exactly_one_primary_and_the_agreement_table_in_the_work():
    # UI review I-2: six columns do not fit the 18rem rail; the table is reference data, under All scenes
    from test_frame import accent_buttons

    html = queue_page(
        [QueueItem("ch1-s003", "borders", 4, "why")], {}, ["ch1"], {("m:1", "pass2-v2"): _Agree()}
    )
    assert len(accent_buttons(html)) == 1
    assert "<a class='btn p' href='/next'>Next scene &rarr;</a>" in html
    work, rail = html[: html.index("class=rail")], html[html.index("class=rail") :]
    assert "href='/chapter/ch1'" in rail and "agreement" not in rail
    assert "<h2>Model agreement</h2>" in work and "<table class=agreement>" in work
    assert "class=chapters" not in html


def test_an_empty_queue_shows_its_primary_disabled_with_the_reason():
    from test_frame import accent_buttons

    html = queue_page([], {})
    (btn,) = accent_buttons(html)
    assert "disabled" in btn and "Next scene" in html and "Nothing is waiting for review" in html


def test_the_queue_kicker_is_not_the_brand_again():
    html = queue_page([QueueItem("ch1-s003", "borders", 4, "why")], {}, ["ch1"])
    assert "<p class=kick>fleet-review</p>" not in html and "<p class=kick>1 chapter</p>" in html


def test_every_scene_status_uses_one_pill_vocabulary(data, store):
    # final review M5: the queue's rows, the scenes table and the borders header use the same pills; stale is its own
    from fleet_review.pages import status_of

    views = scene_views(load_scenes(data), store)
    html = queue_page([QueueItem("ch1-s003", "borders", 2, "stale", kind="stale")], views)
    assert "class='badge" not in html and "<span class='pill stale' data-kind=stale>stale<" in html
    assert "class='pill todo'>not reviewed<" in html
    from dataclasses import replace

    stale = replace(views["ch1-s002"], stale=True)
    assert status_of(stale)[0] == "stale"
    assert "class='pill stale'>stale<" in scene_page(stale, None, False)


def test_borders_page_with_a_card_has_one_accent_button(data, store):
    # final review I1: the card's Save was a second accent button (button.primary)
    from fleet_review.state import card_state
    from test_frame import accent_buttons
    from test_state import confirm_both, draft

    scenes = load_scenes(data)
    confirm_both(store, scenes, "ch1-s002")
    view = scene_views(scenes, store)["ch1-s002"]
    html = scene_page(view, card_state(view, draft(), store), widen=False)
    assert "id=card-save" in html and len(accent_buttons(html)) == 1, accent_buttons(html)


def test_chapter_primary_goes_to_the_first_to_do_item_url_encoded():
    # UI review M-3, final review M7: the primary and the To do list agree, and the link survives a space
    from fleet_review.pages import chapter_page, chapter_summary

    scenes = [{"scene": "a", "state": "stale"}, {"scene": "z #1", "state": "conflict"}]
    html = chapter_page("d1", True, chapter_summary(scenes), scenes)
    assert "<a class='btn p' href='/scene/z%20%231'>Review z #1 →</a>" in html
    todo = html[html.index("<ul class=todo>") :]
    assert todo.index("href='/scene/z%20%231'") < todo.index("href='/scene/a'")
    assert "data-next='z #1'" in html


def test_chapter_plots_sit_on_the_night_film_stage():
    # UI review M-7: the run strip and the alignment plot on the stage, each with its .sect label
    html = chapter_page("ch1", True, _SUM, _SC)
    stage = html[html.index("class='stage plot'") :]
    assert "id=acceptance " in stage and "id=alignment " in stage
    assert html.index("class='stage plot'") > html.index("id=strip ")


def test_pass2_summary_names_the_model_once(data, store):
    # UI review M-13: the header says model and prompt; the work area keeps only the flags
    from fleet_review import pages

    doc = {"model": "demo-model", "prompt_version": "pass2-v2", "entries": [], "flags": []}
    html = pages.pass2_page(_view(data, store), doc, None, None, None, {}, {})
    assert html.count("demo-model, pass2-v2") == 1 and "Flags: none" in html


def test_history_tables_share_their_column_widths(store):
    # UI review M-14: Start and End are separate tables; fixed columns keep them aligned
    store.add("ch1-s001", "border.start", "set", 270.0)
    store.add("ch1-s001", "border.end", "set", 400.0)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert html.count("<colgroup>") == 2 and "class='pill ok'>in effect<" in html


def test_queue_with_nothing_waiting_has_one_disabled_primary():
    from test_frame import accent_buttons

    assert len(accent_buttons(queue_page([], {}))) == 1


@pytest.mark.parametrize(("n", "text"), [(0, "0 saves"), (1, "1 save"), (2, "2 saves")])
def test_history_pill_counts_saves_in_the_singular_and_plural(store, n, text):
    cs = [store.add("ch1-s001", "border.start", "set", 270.0 + i) for i in range(n)]
    html = history_page("ch1-s001", cs)
    assert f"<span class='pill plain'>{text}</span>" in html
    assert "class='btn p'" not in html


def test_chapter_header_names_the_bible_state_and_the_open_scene_has_a_ring_hook():
    html = chapter_page("ch1", False, _SUM, _SC, bible="draft, not confirmed")
    head = html[: html.index("class='cols")]
    assert "1 confirmed · 0 with a problem · bible draft, not confirmed" in head
    assert "data-next='ch1-s002'" in html
    assert "data-next=''" in chapter_page("ch1", False, {**_SUM, "next": None}, _SC)


def _listen_html(data, store, has_v2):
    from fleet_review import pages

    return pages.listen_page(_view(data, store), has_v2=has_v2)


def test_listen_page_has_mark_reviewed_as_its_one_primary(data, store):
    html = _listen_html(data, store, True)
    assert html.count("class='btn p'") == 1 and "id=mark-reviewed class='btn p'>" in html
    assert "id=play-start class=btn>Play from start</button>" in html
    assert "Play the scene through once with a voice first" in html


def test_mark_reviewed_is_disabled_without_a_pass2_draft(data, store):
    html = _listen_html(data, store, False)
    assert (
        "id=mark-reviewed class='btn p' disabled" in html
        and "No pass 2 draft for this scene yet" in html
    )


def test_listen_page_rail_folds_the_open_choices_and_how_it_works(data, store):
    html = _listen_html(data, store, True)
    assert "<h2>Pacing</h2>" in html and "<h2>Voice</h2>" in html and "<h2>Keys</h2>" in html
    assert "<summary>The mod&#x27;s open choices</summary>" in html
    assert "<summary>How this page works</summary>" in html
    assert "id=log-title>Spoken, in order</h2>" in html and ">Not placed</h2>" in html


def test_listen_page_rail_is_built_like_every_other_rail(data, store):
    # final review M6: no extra .side wrapper (it shrank the room's text); the T settings fold away (UI review M-10)
    from fleet_review import pages

    html = _listen_html(data, store, True)
    rail = html[html.index("<aside class=rail") :]
    assert "<div class=side>" not in rail
    assert "<summary>Timing and settings</summary>" in rail
    assert rail.index("<summary>Timing and settings</summary>") < rail.index("id=t-slider")
    reviewed = pages.listen_page(_view(data, store), has_v2=True, reviewed=True)
    assert "<span class='pill ok'>texts reviewed</span>" in reviewed  # the pass 2 page's word


def test_listen_page_has_a_static_spoken_order_list_beside_the_live_log(data, store):
    html = _listen_html(data, store, True)
    assert "<ol id=speech-plan " in html and "<ol id=speech-log " in html
    assert html.index("id=speech-plan") < html.index("id=speech-log")
    assert "voice not measured yet" in html


def test_history_labels_the_leftover_target(store):
    store.add("ch1-x001", "leftover", "set", {"chapter": "ch1", "as": "skip"})
    html = history_page("ch1-x001", store.history("ch1-x001"))
    assert "<h2>Leftover</h2>" in html


def test_scene_page_kicker_words(data, store):
    from fleet_review.pages import KIND_WORDS

    assert KIND_WORDS == {"evt": "in-engine scene", "movie": "movie", "leftover": "leftover"}
    store.add(
        "ch1-x001",
        "leftover",
        "set",
        {"chapter": "ch1", "as": "scene", "start": 25.0, "end": 30.0},
        based_on=load_scenes(data)[0].source_sha256,
    )
    views = scene_views(load_scenes(data, store), store)
    left = scene_page(views["ch1-x001"], None, False)
    assert "Scene ch1-x001 · leftover</p>" in left
    evt = scene_page(views["ch1-s002"], None, False)
    assert "in-engine scene</p>" in evt
