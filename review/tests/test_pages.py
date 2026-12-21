import pytest
from fleet_review.pages import (
    QueuePage,
    chapter_page,
    fine_clock,
    history_page,
    queue_page,
    scene_page,
    window,
)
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


# ---- the queue page: one card in dependency order (ADR 0092) ----

STAGE_OPEN = {1: 0, 2: 3, 3: 0, 4: 0, 5: 0}
WHY_ORDER = (
    "<details><summary>Why this order?</summary><ol><li>Two saves that disagree come first: one has to "
    "win.</li><li>Borders before leftovers: a moved border makes or removes time in no scene.</li><li>Leftovers "
    "before describing: pass 1 describes what the borders hold.</li></ol></details>"
)
SPANS = [(0.0, 10.0), (10.0, 30.0), (30.0, 50.0)]


def qpage(items, **kw):
    base = {
        "items": items,
        "chapters": ["ch1"],
        "chapter": "ch1",
        "progress": None,
        "card_span": None,
        "scenes_spans": SPANS,
        "extent": (0.0, 50.0),
        "decision": None,
        "run_label": None,
        "agreement": {},
        "names_todo": None,
        "view_all": False,
    }
    return queue_page(QueuePage(**(base | kw)))


def card_of(html):
    return html[html.index("<article") : html.index("</article>") + len("</article>")]


BORDER = QueueItem("ch1-s002", "borders", 2, "Nobody has checked these borders yet.", kind="new")


def test_a_border_card_has_one_primary_that_opens_the_scene_and_posts_nothing():
    from test_frame import accent_buttons

    html = qpage([BORDER], card_span=(10.0, 30.0))
    (btn,) = accent_buttons(html)
    assert btn == "<a class='btn p' href='/scene/ch1-s002#borders'>"
    assert "#borders'>Check this scene &rarr;</a>" in html
    assert "data-choice" not in html and "<form" not in html
    card = card_of(html)
    assert card.startswith(
        "<article class='qcard card-rule needs' data-key='[&quot;borders&quot;, &quot;ch1-s002&quot;, "
        "&quot;&quot;]' data-stage=2><p class=sect>Borders</p><h2>ch1-s002</h2>"
        "<p class=reason>Nobody has checked these borders yet.</p>"
    )
    assert "needs you" not in card
    assert card.endswith(
        "<button type=button class=linkish data-skip>Skip for now</button></div>"
        + WHY_ORDER
        + "</article>"
    )
    assert html.index("<article") > html.index("id=moment")


def test_the_card_draws_the_chapter_position_bar():
    card = card_of(qpage([BORDER], card_span=(10.0, 30.0)))
    assert "<div class=posbar role=img aria-label='0:10 to 0:30 of 0:50'>" in card
    assert "<span style='left:20.000%'></span><span style='left:60.000%'></span>" in card
    assert "<b style='left:20.000%;width:40.000%'></b>" in card
    assert "<p class=posbar-time>0:10 to 0:30 of 0:50</p>" in card


def test_a_disagree_card_says_needs_you():
    item = QueueItem("ch1-s002", "borders", 1, "Two saves disagree.", kind="conflict")
    card = card_of(qpage([item], card_span=(10.0, 30.0)))
    assert "<h2>ch1-s002</h2><span class='pill bad'>needs you</span><p class=reason>" in card
    assert "<p class=sect>Disagree</p>" in card and "#borders'>Check this scene &rarr;</a>" in card


def _decision(before=True, line=("e01_007_001", 5), has_table=True):
    from fleet_review.leftovers import Leftover
    from fleet_review.pages import Decision, Neighbour

    lo = Leftover("ch1", 25.0, 30.0, "ch1-s002" if before else None, "ch1-s003")
    if not before:
        lo = Leftover("ch1", 0.0, 4.0, None, "ch1-s001")
    return Decision(
        leftover=lo,
        before=Neighbour("before", "ch1-s002", "evt", 15.0, line) if before else None,
        after=Neighbour("after", lo.after, "movie" if not before else "evt", 20.0, None),
        spoken="1 spoken line, from ch1-s003's event",
        has_table=has_table,
    )


def _leftover_item(d):
    from fleet_review.state import leftover_item

    return leftover_item(d.leftover, "ch1-s001")


def test_a_leftover_card_has_four_equal_choices_the_player_and_the_neighbours():
    import re

    from test_frame import accent_buttons

    d = _decision()
    html = qpage([_leftover_item(d)], card_span=(25.0, 30.0), decision=d)
    assert accent_buttons(html) == []
    card = card_of(html)
    assert re.findall(r"data-choice=(\w+)", card) == ["before", "after", "scene", "skip"]
    assert "<h2><a href='/leftover/ch1/25.000-30.000'>5 s after ch1-s002</a></h2>" in card
    assert (
        "<div class=decision data-chapter='ch1' data-address='25.000-30.000'>"
        "<div class='stage lplayer'><video controls preload=metadata "
        "src='/media/leftover/ch1/25.000-30.000/preview'></video></div>"
        "<p class=nb>Before: <a href='/scene/ch1-s002'>ch1-s002</a> &middot; in-engine scene &middot; 15 s"
        "<q data-event='e01_007_001' data-order='5' hidden></q></p>"
        "<p class=nb>After: <a href='/scene/ch1-s003'>ch1-s003</a> &middot; in-engine scene &middot; 20 s</p>"
        "<p class=spoken>1 spoken line, from ch1-s003&#x27;s event</p></div><div class=acts>"
    ) in card
    assert "<b class=leftover style='left:50.000%;width:10.000%'></b>" in card
    tail = card[card.rindex("data-choice=skip") :]
    assert tail == (
        "data-choice=skip>Nothing to describe here</button>"
        "<button type=button class=linkish data-skip>Skip for now</button></div>"
        + WHY_ORDER
        + "</article>"
    )


def test_a_leftover_card_at_the_chapter_start_has_no_add_before():
    d = _decision(before=False)
    card = card_of(qpage([_leftover_item(d)], card_span=(0.0, 4.0), decision=d))
    assert "data-choice=before" not in card and "data-choice=after" in card
    assert "<h2><a href='/leftover/ch1/0.000-4.000'>4 s before ch1-s001</a></h2>" in card
    assert (
        "Before:" not in card
        and "After: <a href='/scene/ch1-s001'>ch1-s001</a> &middot; movie" in card
    )


def test_a_quote_needs_the_script_table():
    d = _decision(has_table=False)
    card = card_of(qpage([_leftover_item(d)], card_span=(25.0, 30.0), decision=d))
    assert "<q" not in card and "15 s</p>" in card


def test_a_describe_card_runs_from_the_card():
    from test_frame import accent_buttons

    item = QueueItem("ch1-s002", "run-pass1", 4, "The borders are confirmed.", kind="not-run")
    html = qpage([item], card_span=(10.0, 30.0), run_label="pass 1")
    assert len(accent_buttons(html)) == 1
    assert (
        "<button type=button class='btn p' data-run='ch1-s002' data-type='pass1' data-label='pass 1'>"
        "Run pass 1</button>"
    ) in html
    assert "<p class=sect>Describe</p>" in html


@pytest.mark.parametrize(
    ("item", "title", "link"),
    [
        (QueueItem("ch1-s002", "card", 5, "x", kind="card"), "ch1-s002",
         "<a class='btn p' href='/scene/ch1-s002#card'>Open the scene card &rarr;</a>"),
        (QueueItem("ch1-s001", "names", 5, "x", url="/names?filter=undecided&chapter=ch1", kind="names"),
         "Chapter ch1 names",
         "<a class='btn p' href='/names?filter=undecided&amp;chapter=ch1'>Open names &rarr;</a>"),
        (QueueItem("ch1-s001", "bible", 5, "x", url="/chapter/ch1/bible", kind="bible"), "Chapter ch1 story bible",
         "<a class='btn p' href='/chapter/ch1/bible'>Open the story bible &rarr;</a>"),
        (QueueItem("ch1-s002", "pass2", 5, "x", url="/scene/ch1-s002/pass2", kind="pass2"), "ch1-s002",
         "<a class='btn p' href='/scene/ch1-s002/pass2'>Open pass 2 &rarr;</a>"),
    ],
)  # fmt: skip
def test_a_check_card_opens_its_page(item, title, link):
    from test_frame import accent_buttons

    span = None if item.panel in ("names", "bible") else (10.0, 30.0)
    html = qpage([item], card_span=span)
    assert len(accent_buttons(html)) == 1 and link in html
    card = card_of(html)
    assert f"<p class=sect>Check</p><h2>{title}</h2>" in card
    assert ("posbar" in card) == (span is not None)


def test_the_stage_line_shows_the_current_stage_only_with_done_of_total():
    import html as H
    import json
    import re

    from fleet_review.state import Progress

    p = Progress(9, 16, {1: 0, 2: 9, 3: 0, 4: 0, 5: 0}, {1: 0, 2: 5, 3: 2, 4: 0, 5: 0})
    page = qpage([BORDER], card_span=(10.0, 30.0), progress=p)
    m = re.search(r"<p class=stages data-chapter='ch1' data-open='([^']*)'>(.*?)</p>", page)
    assert m and m.group(2) == "<b>Borders</b> <span class=n>9 of 14</span>"
    assert json.loads(H.unescape(m.group(1))) == {"1": 0, "2": 5, "3": 2, "4": 0, "5": 0}
    assert (
        "<div class=progress><p class=progress-line>9 of 16 done in ch1</p><div class=progress-bar "
        "role=progressbar aria-valuenow=9 aria-valuemax=16 aria-label='9 of 16 done in ch1'>"
        "<i style='width:56.250%'></i></div></div>"
    ) in page
    assert page.index("class=progress>") < page.index("class=stages") < page.index("id=moment")


def test_all_clear_has_no_primary():
    from test_frame import accent_buttons

    html = qpage([], chapter="ch1")
    assert accent_buttons(html) == []
    assert "<span class='pill ok'>All caught up</span>" in html
    assert (
        "<section class=empty><p>Nothing is waiting ✓</p><p>Every scene&#x27;s borders are confirmed, no time "
        "sits outside a scene, and every job has run.</p><p><a href='/chapter/ch1'>Open chapter ch1 &rarr;</a>"
        "</p></section>"
    ) in html
    assert "<article" not in html and "Keys" not in html


def test_file_problems_are_notes_above_the_card_never_the_card():
    note = QueueItem("ch1-s001", "bible", 0, "Can't read: bible.draft.json does not parse",
                     url="/chapter/ch1/bible", kind="problem")  # fmt: skip
    html = qpage([note, BORDER], card_span=(10.0, 30.0))
    want = "<p class='note conflict'><a href='/chapter/ch1/bible'>Can&#x27;t read: bible.draft.json does not parse</a></p>"
    assert want in html and html.index(want) < html.index("<article")
    assert (
        "<h2>ch1-s002</h2>" in card_of(html) and "<span class='pill todo'>1 waiting</span>" in html
    )
    alone = qpage([note])
    assert want in alone and "<article" not in alone and "Nothing is waiting" in alone


def test_the_list_view_groups_by_stage_in_order_and_marks_skipped():
    import dataclasses

    from test_frame import accent_buttons

    items = [
        QueueItem("ch1-s001", "borders", 1, "Two saves disagree.", kind="conflict"),
        QueueItem("ch1-s002", "borders", 2, "Nobody has checked.", kind="new"),
        dataclasses.replace(
            QueueItem("ch1-s003", "borders", 2, "Unsure.", kind="low"), skipped=True
        ),
        QueueItem("ch1-s001", "card", 5, "The card waits.", kind="card"),
    ]
    html = qpage(items, view_all=True, agreement={("m:1", "pass2-v2"): _Agree()})
    assert "<h1>All items</h1>" in html and "<article" not in html and accent_buttons(html) == []
    heads = [
        h
        for h in ("Disagree", "Borders", "Leftovers", "Describe", "Check")
        if f"<h2 class=sect>{h}</h2>" in html
    ]
    assert heads == ["Disagree", "Borders", "Check"]
    assert (
        "<li><a href='/scene/ch1-s001#borders'><b>ch1-s001</b> <span>Two saves disagree.</span></a> "
        "<span class='pill bad'>needs you</span></li>"
    ) in html
    assert (
        "<li><a href='/scene/ch1-s002#borders'><b>ch1-s002</b> <span>Nobody has checked.</span></a></li>"
        in html
    )
    assert "<span>Unsure.</span></a> <span class=dim>skipped</span></li>" in html
    assert html.index("<h2>Model agreement</h2>") > html.index("<h2 class=sect>Check</h2>")
    assert "<table class=agreement>" in html


@pytest.mark.parametrize("view_all", [False, True])
def test_the_queue_page_has_no_all_scenes_table(view_all):
    html = qpage([BORDER], card_span=(10.0, 30.0), view_all=view_all)
    assert "All scenes" not in html and "table class=scenes" not in html


def test_the_rail_links_chapters_all_items_names_and_the_card_keys():
    html = qpage([BORDER], card_span=(10.0, 30.0), chapters=["ch1", "ch2"], names_todo=3)
    rail = html[html.index("class=rail") :]
    assert "href='/chapter/ch1'" in rail and "href='/chapter/ch2'" in rail
    assert "<a href='/?view=all'>All items (1)</a>" in rail
    assert "<a href='/names'>Names &middot; 3 to decide</a>" in rail
    assert "<kbd>s</kbd> skip for now" in rail and "<kbd>u</kbd> undo" in rail
    listed = qpage([BORDER], view_all=True, names_todo=None)
    assert "<a href='/names'>Names</a>" in listed and "<kbd>s</kbd>" not in listed


def test_the_queue_header_has_no_primary_and_loads_queue_js():
    html = qpage([BORDER], card_span=(10.0, 30.0))
    assert "<div class=primary></div>" in html and "<p class=kick>Chapter ch1</p>" in html
    assert "/static/queue.js?v=" in html and "<h1>Review queue</h1>" in html
    assert "<p class=kick>Review queue</p>" in qpage([], chapter=None)


def test_history_is_grouped_by_border_newest_first_in_each(store):
    # The maintainer's pick (2026-12-03): one section per border, the row in effect on top.
    s1 = store.add("ch1-s001", "border.start", "confirm", 273.0)
    e1 = store.add("ch1-s001", "border.end", "confirm", 436.0)
    s2 = store.add("ch1-s001", "border.start", "set", 274.043)
    e2 = store.add("ch1-s001", "border.end", "set", 436.013)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    pos = {c.id: html.index(f">#{c.id}<") for c in (s1, e1, s2, e2)}
    start, end = "<h2 tabindex=-1>Start</h2>", "<h2 tabindex=-1>End</h2>"
    assert html.index(start) < pos[s2.id] < pos[s1.id] < html.index(end)
    assert html.index(end) < pos[e2.id] < pos[e1.id]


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


def test_borders_header_says_whose_borders_and_no_consequence(data, store):
    view = scene_views(load_scenes(data), store)["ch1-s002"]
    html = scene_page(view, None, False)
    head = html[: html.index("class=cols") if "class=cols" in html else html.index("class='cols")]
    assert "<p class=kick>Scene ch1-s002</p>" in head  # no event id, no kind words
    assert "<span>Machine borders</span>" in head
    assert "confidence" not in head and "start from" not in head
    assert "class=why" not in head and "keeps" not in html
    assert "<span id=dirty class=dirty hidden>Not saved</span>" in head
    assert "<details class=how><summary>How this page works</summary>" in html
    assert html.index("<details class=how>") < html.index("class='cols")


def test_borders_summary_follows_the_origins(data, store):
    sha = next(s for s in load_scenes(data) if s.scene == "ch1-s002").sha256
    store.add("ch1-s002", "border.start", "set", 11.0, based_on=sha)
    view = scene_views(load_scenes(data, store), store)["ch1-s002"]
    assert "<span>Start yours, end machine</span>" in scene_page(view, None, False)
    store.add("ch1-s002", "border.end", "set", 29.0, based_on=sha)
    view = scene_views(load_scenes(data, store), store)["ch1-s002"]
    assert "<span>Your borders</span>" in scene_page(view, None, False)


def test_border_rows_have_an_error_slot_and_frames_sit_in_a_closed_fold(data, store):
    html = scene_page(scene_views(load_scenes(data), store)["ch1-s002"], None, False)
    for n in ("start", "end"):
        assert f"<div class=border-row id=row-{n}>" in html
        assert (
            f"<span id={n}-moved class=moved hidden></span><span id={n}-bad class=field-error hidden></span>"
            in html
        )
    assert "<details class=frames><summary>Exact frames</summary>" in html
    assert "<details class=frames open" not in html
    assert "<dt>Machine confidence</dt>" in html
    assert "window 0:00 &ndash; 1:00" in html
    assert "id=f-head" in html and "id=f-start" in html and "id=f-end" in html
    assert "<span>Playhead <b id=playhead class=num></b></span>" in html
    assert "<p><span id=dirty" not in html  # the reason lives in the header on the scene page


def test_borders_rail_history_has_no_count_and_the_card_waits_for_confirm(data, store):
    from fleet_review.state import card_state
    from test_state import draft

    view = scene_views(load_scenes(data), store)["ch1-s002"]
    html = scene_page(view, card_state(view, draft(), store), widen=False)
    assert ">History</a>" in html and "saves)" not in html
    rail = html[html.index("class=rail") :]
    assert "How this page works" not in rail
    assert "<p class=empty>Confirm the borders to open the scene card.</p>" in html


def test_history_page_escapes_and_offers_revert(store):
    c = store.add("ch1-s002", "border.end", "set", 41.5, reason="<b>early</b>")
    html = history_page("ch1-s002", [c])
    assert "&lt;b&gt;early&lt;/b&gt;" in html and f"data-revert='{c.id}'" in html


def test_history_shortens_long_values_without_breaking_an_entity(store):
    c = store.add("ch1-s002", "card", "set", "&" * 300)
    html = history_page("ch1-s002", [c])
    assert "&amp</span>" not in html and "&am</span>" not in html and "&a</span>" not in html


def test_history_offers_revert_only_on_what_is_in_effect(store):
    # Acceptance, 2026-12-03: oldest-first rows with a Revert on each led to reverting the import's
    # confirm instead of the maintainer's set. Newest first; Revert only where a row is in effect.
    old = store.add("ch1-s001", "border.start", "confirm", 273.0, producer="manifest")
    new = store.add("ch1-s001", "border.start", "set", 274.043)
    end = store.add("ch1-s001", "border.end", "set", 436.013)
    undo = store.revert(old.id)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert html.index(f"<td class=id>#{undo.id} ") < html.index(f">#{old.id}<"), "newest first"
    assert f"data-revert='{new.id}'" in html and f"data-revert='{end.id}'" in html
    assert f"data-revert='{old.id}'" not in html and f"data-revert='{undo.id}'" not in html
    assert f"<td class=id>#{undo.id} <span>&rarr; #{old.id}</span></td>" in html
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
        "<span id=whole-why class=reason>Not zoomed</span>"
        "<button id=whole disabled aria-describedby=whole-why>Whole chapter</button>"
    ) in html


def test_chapter_shell_has_two_columns_no_rail_and_no_acceptance():
    html = chapter_page("ch1", has_table=False, summary=_SUM, scenes=_SC)
    for needle in [
        "id=strip",
        "id=zoom-band",
        "id=cticks",
        "id=timing",
        "id=alignment",
        "id=axis",
        "id=scene-list",
        "id=panel",
        "class=dpanel",
        "id=panel-col",
        "/static/chapter-plan.js?v=",
        "/static/chapter.js?v=",
        "data-chapter='ch1'",
        "data-table='0'",
    ]:
        assert needle in html, needle
    assert html.index("chapter-plan.js") < html.index("/static/chapter.js")
    assert html.index("run-plan.js") < html.index("chapter-plan.js")
    assert "class=rail" not in html and "id=acceptance" not in html
    assert "At the run" not in html and "To do" not in html
    assert "<details class=timing id=timing>" in html  # closed: no open attribute
    assert "<summary>Timing details</summary>" in html
    assert "data-table='1'" in chapter_page("ch1", has_table=True, summary=_SUM, scenes=_SC)


def test_chapter_nav_is_queue_and_story_bible():
    html = chapter_page("ch1", has_table=False, summary=_SUM, scenes=_SC)
    nav = html[html.index("<nav>") : html.index("</nav>")]
    assert "href='/'>Queue</a>" in nav and "href='/chapter/ch1/bible'>Story bible</a>" in nav
    assert "/next" not in nav


def test_chapter_header_has_one_pill_one_count_and_review_next():
    html = chapter_page(
        "ch1", False, {**_SUM, "problems": 1, "to_review": 2, "next": "ch1-s002"}, _SC
    )
    head = html[html.index("class=phead") : html.index("</h1>") + 400]
    assert "<p class=kick>Chapter</p>" in head
    assert "3 to review" in head  # to_review + problems + leftovers (none in _SUM)
    assert "<span class=dim>1 with a problem</span>" in head
    assert "href='/scene/ch1-s002'>Review next →</a>" in html
    assert "class=why" not in head  # the reason only while disabled


def test_chapter_header_has_no_count_text_without_a_problem():
    html = chapter_page("ch1", False, _SUM, _SC)
    head = html[html.index("class=pstat") : html.index("class=primary")]
    assert "problem" not in head and "<span class=dim>" not in head


def test_chapter_review_next_disabled_says_why():
    html = chapter_page("ch1", False, {**_SUM, "next": None, "to_review": 0, "problems": 0}, _SC)
    assert (
        "<button class='btn p' disabled aria-describedby=next-why>Review next →</button>"
        "<span class=why id=next-why>Every scene is confirmed</span>"
    ) in html


def test_chapter_how_fold_carries_footage_coverage_and_bible():
    html = chapter_page(
        "ch1",
        False,
        {**_SUM, "coverage": 95, "leftovers": 1, "leftover_secs": 8.0},
        _SC,
        bible="draft",
    )
    fold = html[html.index("How this page works") :]
    assert "1:30 of footage; scenes cover 95% of it." in fold
    assert "1 leftover (8 s)." in fold and "Story bible: draft." in fold


def test_queue_and_chapter_share_the_leftover_acts():
    from pathlib import Path

    from fleet_review import pages

    assert pages.leftover_acts.__doc__  # one helper, used by both pages
    src = Path(pages.__file__).read_text(encoding="utf-8")
    assert src.count("data-skip>Skip for now") == 1


def test_chapter_page_escapes_the_chapter_id():
    html = chapter_page("<b>", has_table=False, summary=_SUM, scenes=_SC)
    assert "<b>" not in html and "&lt;b&gt;" in html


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
    "listen", "back-borders", "primary", "primary-why", "notes", "withbar", "voice", "rate", "rate-value",
    "pace-recorded", "pace-wait", "use-rate", "no-voices", "video", "box", "clock", "strip-title", "strip-mode",
    "strip", "script-sec", "hearing", "hear-seg", "dirty", "use-suggested", "save-edits", "save-why", "script",
    "script-empty", "unplaced-title", "unplaced", "switches", "t-slider", "t-out", "t-note", "t-new",
    "save-t", "t-why", "copy-settings", "settings-text", "run-pass2", "run-pass2-why", "close-note",
    "presswait-note", "said",
)  # fmt: skip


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
        "data-end='30.000' data-has-v2='0' data-pass2-sha=''" in html
    )
    assert "<div id=said class=sr-only aria-live=polite></div>" in html
    assert "<button type=button id=run-pass2 disabled aria-describedby=run-pass2-why>" in html
    for text in (
        pages.RUN_PASS2_WHY,
        pages.CLOSE_NOTE,
        pages.NO_VOICES,
        pages.T_NOTE,
        pages.PRESSWAIT_NOTE,
    ):
        assert text in html
    assert "pass2join.js" in html and "listen-review.js" in html


def test_listen_page_carries_the_pass2_sha(data, store):
    from fleet_review import pages

    html = pages.listen_page(_view(data, store), has_v2=True, sha="ab" * 32)
    assert f"data-has-v2='1' data-pass2-sha='{'ab' * 32}'" in html


def test_listen_page_has_one_primary_play_from_start_and_no_rail_or_log(data, store):
    html = _listen_html(data, store, True)
    assert html.count("class='btn p'") == 1
    assert (
        "<button type=button id=primary class='btn p' data-act=play aria-describedby=primary-why>Play from start</button>"
        in html
    )
    for gone in (
        "id=mark-reviewed",
        "id=play-start",
        "id=speech-plan",
        "id=speech-log",
        "<aside class=rail",
        "Spoken, in order",
        "Heard so far",
        "id=save-rate",
        "id=rate-out",
        "id=entries",
    ):
        assert gone not in html, gone


def test_listen_page_header_kicker_back_link_and_pill(data, store):
    from fleet_review import pages

    html = _listen_html(data, store, True)
    assert "<p class=kick>Scene ch1-s002 · 0:20</p><h1>Listening room</h1>" in html
    back = html.index("id=back-borders")
    assert back < html.index("<h1>") and "&larr; Back to borders" in html[back : back + 80]
    assert "href='/scene/ch1-s002'" in html[back - 40 : back + 80]
    assert "<span class='pill todo'>not reviewed</span>" in html
    reviewed = pages.listen_page(_view(data, store), has_v2=True, reviewed=True)
    assert "<span class='pill ok'>texts reviewed</span>" in reviewed
    none = _listen_html(data, store, False)
    pstat = none[none.index("<div class=pstat>") :].split("</div>")[0]
    assert "pill" not in pstat and "<span class=dim>No pass 2 draft</span>" in pstat
    bad = pages.listen_page(_view(data, store), unreadable=True)
    assert (
        "<span class='pill bad'>pass 2 draft unreadable</span>" in bad
        and "No pass 2 draft" not in bad
    )


def test_listen_page_bar_how_fold_and_order(data, store):
    html = _listen_html(data, store, True)
    assert "<details class=how><summary>How this page works</summary>" in html
    # heard counts with or without a voice (ADR 0093): the fold must not say a voice is needed
    how = html[html.index("class=how>") : html.index("</details>", html.index("class=how>"))]
    assert "Play the scene." in how and "with a voice or without one" in how
    assert "Play the scene with a voice" not in how
    assert (
        html.index("class=how>")
        < html.index("id=withbar")
        < html.index("class=player")
        < html.index("id=script ")
    )
    assert "<output id=rate-value for=rate>1.0&times;</output>" in html
    assert "<button type=button id=use-rate hidden>Use this rate</button>" in html
    assert "<button type=button id=pace-wait aria-pressed=true>Wait at boxes</button>" in html
    assert "<button type=button id=pace-recorded aria-pressed=false>As recorded</button>" in html
    assert "<p id=no-voices class=note hidden><b>No voices.</b>" in html
    tail = html[html.index("id=script ") :]
    for heading in (
        ">Not placed</h2>",
        "<h2>Keys</h2>",
        "<h2>This scene</h2>",
        "<summary>The mod&#x27;s open choices</summary>",
        "<summary>Timing and settings</summary>",
    ):
        assert heading in tail, heading
    assert "href='/scene/ch1-s002/pass2'>Pass 2 texts</a>" in tail
    assert "Pass 2 texts" not in _listen_html(data, store, False)


def test_listen_page_movie_pacing_is_as_recorded_with_the_reason(data, store):
    from dataclasses import replace

    from fleet_review import pages

    view = _view(data, store)
    html = pages.listen_page(replace(view, borders=replace(view.borders, kind="movie")))
    assert "<button type=button id=pace-recorded aria-pressed=true>As recorded</button>" in html
    assert (
        "<button type=button id=pace-wait aria-pressed=false disabled aria-describedby=pace-why>Wait at boxes</button>"
        in html
    )
    assert "<span id=pace-why class=reason>Movies have no text boxes</span>" in html


def test_listen_page_save_t_starts_disabled_with_its_reason(data, store):
    from fleet_review import pages

    html = _listen_html(data, store, True)
    assert "<button type=button id=save-t disabled aria-describedby=t-why>Save T</button>" in html
    assert f"<span id=t-why class=reason>{pages.T_UNCHANGED}</span>" in html


def test_frame_draws_no_pill_without_a_status_and_a_muted_fact():
    from fleet_review.pages import frame

    html = frame(kicker="k", title="t", status=None, summary="", fact="Nothing yet", work="")
    assert (
        "<div class=pstat><span class=dim>Nothing yet</span></div>" in html and "pill" not in html
    )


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
    # the header shows the scene and its length, not the event (ADR 0093): the event must not leak raw either
    assert "a'b<c" not in html and "a&#x27;b&lt;c" in html and "e<1>" not in html


def test_the_scene_page_and_the_chapter_panel_link_the_room(data, store):
    from fleet_review import pages
    from fleet_review.pages import asset

    assert "href='/scene/ch1-s002/listen'" in pages.scene_page(_view(data, store), None, False)
    js = asset("chapter.js").decode("utf-8")
    # the scene panel and the line view both carry ▶ Listen (#p-listen) into the scene's room
    assert 'link("p-listen", `/scene/${enc(' in js and "/listen`" in js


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


def test_chapter_page_lists_every_scene_with_a_listen_link():
    from fleet_review.pages import asset

    assert "id=scene-list" in chapter_page("ch1", False, _SUM, _SC)
    js = asset("chapter.js").decode("utf-8")
    # one row per scene: a.btn.listen to the room, named by the scene's range
    assert "scene-list" in js and '"btn listen"' in js and "/listen`" in js
    assert "`Listen to ${range(" in js


def test_chapter_js_draws_the_new_page():
    from fleet_review.pages import asset

    js = asset("chapter.js").decode("utf-8")
    for needle in (
        "ChapterPlan.items(",
        "ChapterPlan.resolve(",
        "wireLeftover(",
        "takeToast()",
        "lo-tpl",
        "/api/queue/skip",
        "No choices is ticked",
        "panel-host",
        "(max-width: 60rem)",
        '"game event"',
        "/listen`",
        "history.replaceState",
    ):
        assert needle in js, needle
    assert (
        "ev.code" not in js
        and 'getElementById("acceptance")' not in js
        and "drawAcceptance" not in js
    )


def test_chapter_js_row_buttons_one_save_at_a_time_and_the_ring_on_lines():
    from fleet_review.pages import asset

    js = asset("chapter.js").decode("utf-8")
    assert '"row-open rowbtn"' in js and '"rowbtn"' in js  # the canonical row-button kind
    # one choice save at a time: the form and the line box are disabled while one is pending
    assert "let saving = false;" in js and "if (saving) return;" in js
    # Skip for now and the leftover choices share one lock, with aria-busy on .acts
    assert "aria-busy" in js and "[data-choice], [data-skip]" in js
    # the ring marks the selected line, or the keyboard cursor while the plot has focus
    assert 'sel?.kind === "l"' in js and "document.activeElement === plot" in js


def test_listen_scripts_set_text_safely_and_are_served():
    from fleet_review import pages

    assert pages.LISTEN_SCRIPTS == (
        "pass2join.js",
        "pass2-plan.js",
        "listen-plan.js",
        "listen-review.js",
        "listen.js",
        "listen-strip.js",
        "listen-panel.js",
    )
    for name in pages.LISTEN_SCRIPTS:
        assert name in pages.assets(), name
        js = pages.asset(name).decode("utf-8")
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert sink not in js, (name, sink)


def test_the_bar_height_feeds_the_rooms_sticky_offsets():
    # the room's player and script head stick under the header bar, whose height wraps on narrow screens: review.js
    # measures it into --bar-h, and the sticky rules read it (with a fallback for the first paint)
    from fleet_review import pages

    js = pages.asset("review.js").decode("utf-8")
    pad = js[js.index("function padUnderBar") :].split("\n}\n")[0]
    assert 'setProperty("--bar-h", `${h}px`)' in pad
    css = pages.asset("review.css").decode("utf-8")
    assert "top: calc(var(--bar-h, 3.5rem) + var(--space-3))" in css
    assert "top: var(--bar-h, 3.5rem)" in css


def test_the_room_hides_what_carries_hidden():
    # the global button rule and .vfield's grid outrank the UA's [hidden]: #use-rate, #use-suggested, #save-edits
    # and #hearing showed on every load (task 3 review); an id-scoped rule outranks both
    from fleet_review import pages

    css = pages.asset("review.css").decode("utf-8")
    assert "#listen [hidden] { display: none; }" in css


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
    assert s["total"] == 4 and s["done"] == 1 and s["to_review"] == 1 and s["problems"] == 1
    assert s["next"] == "b" and s["leftovers"] == 0 and s["next_url"] is None


_LO = [{"start": 25.0, "end": 30.0, "url": "/leftover/d1/25.000-30.000"}]


def test_chapter_summary_line_counts_coverage_and_leftovers():
    from fleet_review.pages import chapter_page, chapter_summary

    done = [{"scene": "a", "state": "done"}, {"scene": "b", "state": "done"}]
    html = chapter_page("d1", True, chapter_summary(done, _LO, 90), done)
    assert "scenes cover 90% of it." in html and "1 leftover (5 s)." in html
    two = _LO + [{"start": 40.0, "end": 42.5, "url": "/leftover/d1/40.000-42.500"}]
    html = chapter_page("d1", True, chapter_summary(done, two, 80), done)
    assert "scenes cover 80% of it." in html and "2 leftovers (7.5 s)." in html
    html = chapter_page("d1", True, chapter_summary(done, [], 100), done)
    assert "scenes cover 100% of it." in html and "leftover (" not in html.lower()


def test_a_leftover_keeps_the_chapter_from_being_all_confirmed():
    from fleet_review.pages import chapter_page, chapter_summary

    done = [{"scene": "a", "state": "done"}]
    html = chapter_page("d1", True, chapter_summary(done, _LO, 90), done)
    assert "1 to review" in html and "all confirmed" not in html
    assert "<a class='btn p' href='/leftover/d1/25.000-30.000'>Review next →</a>" in html


def test_a_scene_to_review_still_comes_before_a_leftover():
    from fleet_review.pages import chapter_page, chapter_summary

    sc = [{"scene": "a", "state": "new"}]
    html = chapter_page("d1", True, chapter_summary(sc, _LO, 90), sc)
    assert "<a class='btn p' href='/scene/a'>Review next →</a>" in html and "2 to review" in html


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
    assert "2 to review" in html and "<span class=dim>1 with a problem</span>" in html
    assert "<a class='btn p' href='/scene/b'>Review next →</a>" in html
    assert "href='/chapter/d1/bible'>Story bible</a>" in html and "id=alignment-keys" in html
    assert "In story order" in html


def test_review_next_puts_a_problem_before_story_order():
    from fleet_review.pages import chapter_page, chapter_summary

    # "a" (stale) comes first in story order, "z" (conflict) last: Review next still opens z
    scenes = [
        {"scene": "a", "state": "stale"},
        {"scene": "m", "state": "done"},
        {"scene": "z", "state": "conflict"},
    ]
    html = chapter_page("d1", True, chapter_summary(scenes), scenes)
    assert "href='/scene/z'>Review next →</a>" in html and "class=todo" not in html


def test_review_next_is_url_encoded_and_the_fold_has_the_footage_length():
    from fleet_review.pages import chapter_page, chapter_summary

    scenes = [{"scene": "a b", "state": "new", "end": 172.0}]
    html = chapter_page("d1", True, chapter_summary(scenes), scenes)
    assert "href='/scene/a%20b'>Review next →</a>" in html
    assert "2:52 of footage" in html[html.index("How this page works") :]


class _Agree:
    n, recall, kappa, trusted = 4, 0.9, 0.8, True


def test_the_agreement_table_is_in_the_list_views_work_not_the_rail():
    # UI review I-2: six columns do not fit the 18rem rail; the table is reference data, under the list view (ADR 0092)
    html = qpage([BORDER], view_all=True, agreement={("m:1", "pass2-v2"): _Agree()})
    work, rail = html[: html.index("class=rail")], html[html.index("class=rail") :]
    assert "href='/chapter/ch1'" in rail and "agreement" not in rail
    assert "<h2>Model agreement</h2>" in work and "<table class=agreement>" in work
    card = qpage([BORDER], card_span=(10.0, 30.0), agreement={("m:1", "pass2-v2"): _Agree()})
    assert "agreement" not in card


def test_the_queue_kicker_is_not_the_brand_again():
    html = qpage([BORDER], card_span=(10.0, 30.0))
    assert "<p class=kick>fleet-review</p>" not in html


def test_every_scene_status_uses_one_pill_vocabulary(data, store):
    # final review M5: the borders header and status_of use the same pills; stale is its own
    from fleet_review.pages import status_of

    views = scene_views(load_scenes(data), store)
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
    assert "<a class='btn p' href='/scene/z%20%231'>Review next →</a>" in html
    assert "data-next='z #1'" in html


def test_chapter_plots_sit_on_the_night_film_stage():
    # UI review M-7: the run strip and the alignment plot on the stage, each with its .sect label
    html = chapter_page("ch1", True, _SUM, _SC)
    stage = html[html.index("class='stage plot'") :]
    assert "id=alignment " in stage and "id=axis " in stage
    assert html.index("class='stage plot'") > html.index("id=strip ")


@pytest.mark.parametrize(
    ("t", "text"), [(84.0, "1:24.00"), (59.999, "1:00.00"), (0.5, "0:00.50"), (274.043, "4:34.04")]
)
def test_fine_clock_rounds_centiseconds(t, text):
    assert fine_clock(t) == text


def test_history_says_in_effect_once_and_kinds_in_sentence_case(store):
    store.add("ch1-s001", "border.start", "confirm", 273.0)
    store.add("ch1-s001", "border.start", "set", 274.043)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert "<td class=w>Confirm</td>" in html and "<td class=w>Set</td>" in html
    assert "class='kind" not in html and "class='live'" not in html
    assert html.count("in effect") == 1 and "<span class='pill ok'>in effect</span>" in html
    assert "<button type=button class=btn data-revert=" in html  # ink, not a chip colour


def test_history_header_link_fold_and_switch(store):
    store.add("ch1-s001", "border.start", "set", 270.0)
    store.add("ch1-s001", "border.end", "set", 400.0)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    head = html[: html.index("<div class=work>")]
    assert "pill" not in head and "save" not in head and "Your corrections, newest first" in head
    assert "<details class=how><summary>How this page works</summary>" in html
    back = "<a class=back href='/scene/ch1-s001'>&larr; Back to the scene</a>"
    assert html.index(back) < html.index("<div id=history-tables>")
    assert html.index(
        "</div><p class=ids><label class=check><input type=checkbox id=show-ids> Show record ids</label></p>"
    ) > html.index("<div id=history-tables>")


def test_history_values_are_clock_times_and_counts_with_json_behind_the_ids(store):
    import re

    store.add("ch1-s001", "border.start", "set", 84.0)
    store.add("ch1-s001", "pass2", "set", {"entries": [{"id": f"e{i}"} for i in range(7)]})
    store.add(
        "ch1-s001",
        "pass2.verdict",
        "set",
        {"model": "m", "entries": {f"e{i}": "correct" for i in range(5)}},
    )
    store.add("ch1-s001", "card", "set", {"time_of_day": "day"})
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert "<td class='v num'>1:24.00</td>" in html
    assert (
        "<td class=v>7 texts<span class=json>" in html
        and "<td class=v>5 verdicts<span class=json>" in html
    )
    assert "<td class=v>the scene card<span class=json>" in html
    for name in ("Start", "Pass 2 texts", "Verdicts", "Scene card"):
        assert f"<h2 tabindex=-1>{name}</h2>" in html
    assert re.search(r"<td class='when dim'>\d{1,2} [A-Z][a-z]{2}, \d\d:\d\d</td>", html)


def test_revert_names_the_value_that_comes_back(store):
    store.add("ch1-s001", "border.start", "confirm", 84.0)
    store.add("ch1-s001", "border.start", "set", 85.5)
    store.add("ch1-s001", "border.end", "set", 120.0)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert "data-back='Start is 1:24.00 again.'" in html
    assert "data-back='End is the machine&#x27;s again.'" in html


def test_history_place_clicks_revert_per_entity_with_their_own_message(store):
    a1 = store.add("ch1", "place", "set", {"id": "char-01", "x": 0.1, "y": 0.1})
    b1 = store.add("ch1", "place", "set", {"id": "char-02", "x": 0.2, "y": 0.2})
    b2 = store.add("ch1", "place", "set", {"id": "char-02", "x": 0.3, "y": 0.3})
    html = history_page("ch1", store.history("ch1"))
    assert f"data-revert='{a1.id}' data-back='Placed speakers is the machine&#x27;s again.'" in html
    assert f"data-revert='{b2.id}' data-back='Placed speakers: the earlier value is back.'" in html
    assert f"data-revert='{b1.id}'" not in html


def test_history_ids_and_an_undo_copy(store):
    c = store.add("ch1-s001", "border.start", "set", 84.0)
    r = store.revert(c.id)
    u = store.undo_revert(r.id)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert f"<td class=id>#{r.id} <span>&rarr; #{c.id}</span></td>" in html
    assert "<span class=dim>reverted</span>" in html and "reverted by" not in html
    assert "<td class=v>undoes 1:24.00</td>" in html
    assert (
        "<td class='why dim'>undid a revert</td>" in html and f"undoes revert #{r.id}" not in html
    )
    assert f"data-revert='{u.id}'" in html


def test_history_tables_share_their_column_widths(store):
    # UI review M-14: Start and End are separate tables; fixed columns keep them aligned
    store.add("ch1-s001", "border.start", "set", 270.0)
    store.add("ch1-s001", "border.end", "set", 400.0)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert html.count("<colgroup>") == 2 and "class='pill ok'>in effect<" in html


@pytest.mark.parametrize("n", [0, 1, 2])
def test_history_header_has_no_count_and_no_primary(store, n):
    cs = [store.add("ch1-s001", "border.start", "set", 270.0 + i) for i in range(n)]
    html = history_page("ch1-s001", cs)
    assert "pill plain" not in html
    assert "class='btn p'" not in html


def test_chapter_header_names_the_bible_state_and_the_open_scene_has_a_ring_hook():
    html = chapter_page("ch1", False, _SUM, _SC, bible="draft, not confirmed")
    assert "Story bible: draft, not confirmed." in html[html.index("How this page works") :]
    assert "data-next='ch1-s002'" in html
    assert "data-next=''" in chapter_page("ch1", False, {**_SUM, "next": None}, _SC)


def _listen_html(data, store, has_v2):
    from fleet_review import pages

    return pages.listen_page(_view(data, store), has_v2=has_v2)


def test_history_labels_the_leftover_target(store):
    store.add("ch1-x001", "leftover", "set", {"chapter": "ch1", "as": "skip"})
    html = history_page("ch1-x001", store.history("ch1-x001"))
    assert "<h2 tabindex=-1>Leftover</h2>" in html


def test_history_page_loads_its_script_and_review_js_no_longer_reloads_on_revert(store):
    from fleet_review.pages import asset, asset_url

    store.add("ch1-s001", "border.start", "set", 270.0)
    html = history_page("ch1-s001", store.history("ch1-s001"))
    assert asset_url("history.js") in html
    js = asset("history.js").decode()
    assert "/undo`" in js and "location.reload" not in js
    review = asset("review.js").decode()
    assert "revertButtons" not in review
    # U is a fallback: a page's own U handler (queue, chapter, listen, pass 2) prevents the default and wins
    assert "e.defaultPrevented" in review and 'querySelector("#toast.show .undo")' in review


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
    assert "Scene ch1-x001</p>" in left and "leftover</p>" not in left
    evt = scene_page(views["ch1-s002"], None, False)
    assert "Scene ch1-s002</p>" in evt and "in-engine scene</p>" not in evt


# the leftover page (ADR 0090): the scene page's stage bounded to the leftover, four equal choices, no primary


def _work_of(html):
    return html[html.index("<div class=work>") : html.index("<aside")]


def test_the_leftover_page_has_four_equal_choices_and_no_primary():
    import re

    from fleet_review.pages import leftover_page
    from test_frame import accent_buttons

    d = _decision()
    html = leftover_page(d, cuts=[20.0, 26.5, 40.0], others=[])
    assert accent_buttons(html) == [] and "class='btn p'" not in html
    assert re.findall(r"data-choice=(\w+)", html) == ["before", "after", "scene", "skip"]
    assert "id=confirm" not in html and "id=save" not in html
    assert "<h1>5.0 s in no scene</h1>" in html and "<p class=kick>Leftover · ch1</p>" in html
    assert (
        "<span class='pill todo'>leftover</span><span>after ch1-s002, before ch1-s003</span>"
        in html
    )
    work = _work_of(html)
    # no text after the choices: the four buttons close the work area
    assert work.endswith("data-choice=skip>Nothing to describe here</button></div></div>")
    assert "Skip for now" not in work


def test_the_leftover_page_stage_is_bounded_to_the_leftover():
    import json
    from html import unescape

    from fleet_review.pages import leftover_page

    html = leftover_page(_decision(), cuts=[20.0, 26.5, 40.0], others=[])
    sec = html[
        html.index("<section id=borders") : html.index(">", html.index("<section id=borders"))
    ]
    for attr in (
        "data-mode=leftover",
        "data-chapter='ch1'",
        "data-address='25.000-30.000'",
        "data-lo='25.000'",
        "data-hi='30.000'",
        "data-start='25.000'",
        "data-end='30.000'",
        "data-from='23.000'",
        "data-to='32.000'",
    ):
        assert attr in sec, attr
    ticks = json.loads(unescape(sec[sec.index("data-ticks='") + 12 : sec.rindex("'")]))
    assert ticks == [{"t": 26.5, "kind": "cut"}]  # the neighbours' cuts inside the window only
    assert (
        "<video id=video controls preload=auto src='/media/leftover/ch1/25.000-30.000/preview'>"
        in html
    )
    assert "<span class=k-scene>leftover</span>" in html and "game event" not in html
    assert "id=start" in html and "id=end" in html and "id=snap" in html
    assert "data-set=start" in html and "data-goto=end" in html
    # the decision block without its player: the stage is the player
    assert "lplayer" not in html and html.count("<video") == 1
    assert "<p class=nb>Before: <a href='/scene/ch1-s002'>ch1-s002</a>" in html
    assert "<p class=spoken>1 spoken line, from ch1-s003&#x27;s event</p>" in html
    assert "/static/leftover.js?v=" in html
    assert "comes back" not in _work_of(html)  # ruling R4 (the closed fold in the rail may say it)


def test_the_leftover_page_at_the_chapter_start_has_no_add_before():
    import re

    from fleet_review.pages import leftover_page

    html = leftover_page(_decision(before=False), cuts=[], others=[])
    assert re.findall(r"data-choice=(\w+)", html) == ["after", "scene", "skip"]
    assert "<span>before ch1-s001</span>" in html


def test_the_leftover_page_summary_after_the_last_scene():
    from fleet_review.leftovers import Leftover
    from fleet_review.pages import Decision, Neighbour, leftover_page

    lo = Leftover("ch1", 50.0, 53.0, "ch1-s003", None)
    d = Decision(
        lo, Neighbour("before", "ch1-s003", "evt", 20.0, None), None, "No spoken lines", False
    )
    html = leftover_page(d, cuts=[], others=[])
    assert "<span>after ch1-s003</span>" in html and "data-choice=after" not in html


def test_the_leftover_page_rail():
    from fleet_review.leftovers import Leftover
    from fleet_review.pages import leftover_page

    other = Leftover("ch1", 0.0, 4.0, None, "ch1-s001")
    html = leftover_page(_decision(), cuts=[], others=[other])
    rail = html[html.index("<aside") :]
    assert (
        "<h2>To do</h2><ul class=todo><li><a href='/leftover/ch1/0.000-4.000'><span>before ch1-s001</span>"
        "<span class=n>4 s</span></a></li></ul>"
    ) in rail
    assert "<h2>Keys</h2>" in rail and "Snap to cuts and events" in rail
    assert (
        "<details><summary>How this page works</summary><p>Trim with the sliders, then Make it a scene: what you "
        "trim off comes back as a smaller leftover.</p><p>Add to the scene before or after takes the whole leftover; "
        "to give a neighbour only part, move its border on its own page.</p></details>"
    ) in rail
    assert "<h2>To do</h2><p class='todo-none'>" in leftover_page(_decision(), cuts=[], others=[])


def test_stretch_changed_lists_what_covers_it_now():
    from fleet_review.pages import stretch_changed_page

    html = stretch_changed_page(
        "ch1",
        25.0,
        33.0,
        [
            ("/scene/ch1-s002", "ch1-s002", 10.0, 30.0),
            ("/leftover/ch1/30.000-34.000", "Leftover", 30.0, 34.0),
        ],
    )
    assert "<p class=kick>Leftover · ch1</p><h1>This stretch changed</h1>" in html
    assert "<span class='pill stale'>changed</span><span>0:25 to 0:33</span>" in html
    assert "<a href='/scene/ch1-s002'><b>ch1-s002</b>" in html
    assert "<a href='/leftover/ch1/30.000-34.000'><b>Leftover</b>" in html
    assert "data-choice" not in html and "class='btn p'" not in html
    empty = stretch_changed_page("ch1", 25.0, 33.0, [])
    assert "No scene or leftover covers it now." in empty


def test_a_neighbour_of_an_unknown_kind_says_its_kind_as_the_scene_page_does():
    # fix wave 15: one fallback on both pages (the kind itself), never "movie" for something that is not one
    from fleet_review.pages import Neighbour, _neighbour_line

    line = _neighbour_line(Neighbour("before", "ch1-s002", "cutscene", 15.0, None), "Before", False)
    assert "&middot; cutscene &middot;" in line


def test_a_reason_and_scene_id_are_escaped_on_the_card_and_in_the_list():
    # fix wave 8: markup, quotes and & in a scene id or a reason are text, never markup
    import json
    from html.parser import HTMLParser

    scene, reason = "ch1-<b>'q\"&", "Moved <b>it</b> & \"more\" 'here'."
    item = QueueItem(scene, "borders", 2, reason, kind="new")

    class Grab(HTMLParser):
        def __init__(self):
            super().__init__()
            self.keys, self.text = [], []

        def handle_starttag(self, tag, attrs):
            self.keys += [v for k, v in attrs if k == "data-key"]

        def handle_data(self, d):
            self.text.append(d)

    for html in (qpage([item], card_span=(10.0, 30.0)), qpage([item], view_all=True)):
        g = Grab()
        g.feed(html)
        said = "".join(g.text)
        assert reason in said and scene in said
    g = Grab()
    g.feed(card_of(qpage([item], card_span=(10.0, 30.0))))
    assert [json.loads(k) for k in g.keys] == [list(item.key)]


def test_leftover_stage_has_frames_without_confidence_and_keeps_its_dirty_reason():
    from fleet_review.pages import leftover_page

    html = leftover_page(_decision(), cuts=[], others=[])
    assert "<details class=frames><summary>Exact frames</summary>" in html
    assert "Machine confidence" not in html and "id=row-start" in html
    assert "<p><span id=dirty class=dirty hidden></span></p>" in html


def test_leftover_wiring_and_toast_restore_live_in_review_js_once():
    from fleet_review.pages import asset

    review = asset("review.js").decode("utf-8")
    queue = asset("queue.js").decode("utf-8")
    for name in (
        "function keepToast(",
        "function takeToast(",
        "function undoFor(",
        "function wireLeftover(",
    ):
        assert name in review, name
    assert "wireLeftover(" in queue and "takeToast()" in queue and "undoFor(" in queue
    assert "This stretch changed" not in queue and "/revert`" not in queue


def test_history_names_target_offers_revert_without_a_toast_undo(store):
    # the server refuses Undo for names (400: the names keep their own Undo), so the button must not promise one
    n = store.add("ch1", "names", "set", {"id": "char-01", "name": "Ada"})
    html = history_page("ch1", store.history("ch1"))
    assert f"data-revert='{n.id}'" in html and "data-no-undo" in html
    other = store.add("ch1", "place", "set", {"id": "char-01", "x": 0.1, "y": 0.1})
    html = history_page("ch1", store.history("ch1"))
    assert f"data-revert='{other.id}' data-back=" in html
    assert html.count("data-no-undo") == 1


def test_history_js_checks_ok_on_redraw_and_keeps_the_undone_answer():
    from fleet_review.pages import asset

    js = asset("history.js").decode()
    assert "if (!r.ok) throw" in js
    assert "data-no-undo" in js or "noUndo" in js
    undo = js[js.index("async function undo") : js.index("let busy")]
    # the Undo is written once the POST returns: a failing redraw must not turn "Undone." into an error
    assert undo.index("try { await redraw") < undo.index('toast("Undone.")')
    assert "catch (_)" in undo and undo.count("catch (") == 2


EDITOR_IDS = (
    "edit", "primary", "primary-why", "video", "clock", "entries-title", "dirty", "next-problem", "next-why",
    "start", "start-note", "start-model", "start-failed", "start-blank", "entries", "fact-counts", "stop-using",
    "said",
)  # fmt: skip


def test_the_editor_page_carries_the_mockups_parts(data, store):
    from fleet_review import pages

    html = pages.editor_page(_view(data, store, "ch1-s001"))
    for name in EDITOR_IDS:
        assert f"id={name} " in html or f"id={name}>" in html, name
    assert "<h1>Edit pass 2</h1>" in html and "Scene ch1-s001 · 0:10" in html
    assert "<span class='pill todo'>not in use</span>" in html
    assert "class='split pin-player'" in html, "the compact pinned player under 62rem (ADR 0101)"
    assert "src='/media/ch1-s001/preview?from=0.000&to=10.000'" in html
    assert "<details class=how><summary>How this page works</summary>" in html
    assert html.count("class='btn p'") == 1, "one primary"
    # final review T9-4: no live control before the draft loads (editor.js shows it once there is a draft)
    assert "<button type=button id=next-problem aria-describedby=next-why hidden>" in html
    assert "href='/scene/ch1-s001/listen'" in html and "href='/chapter/ch1/bible'" in html
    for s in pages.EDITOR_SCRIPTS:
        assert f"/static/{s}?v=" in html, s


def test_the_editor_is_for_movie_and_in_engine_scenes(client):
    assert client.get("/scene/ch1-s002/edit").status_code == 200
    assert client.get("/scene/ch1-s001/edit").status_code == 200
    assert client.get("/scene/nope/edit").status_code == 404


def test_the_editor_scripts_are_served():
    from fleet_review import pages

    assert {"editor-plan.js", "editor.js"} <= set(pages.assets())


def test_the_compact_player_pins_to_the_top_under_62rem():  # ADR 0101
    import re

    from cssfacts import css, decls

    blocks = re.finditer(r"@media \(max-width: 61\.99rem\) \{((?:[^{}]*\{[^{}]*\})*)\s*\}", css())
    assert any(".split.pin-player .player {" in m.group(1) for m in blocks), (
        "inside the under-62rem block"
    )
    assert decls(".split.pin-player .player")["position"] == "sticky"
    assert decls(".split.pin-player .player")["top"] == "var(--bar-h, 3.5rem)"
    assert decls(".split.pin-player .stage video")["height"] == "var(--player-compact-h)"
    assert decls(".pin-player")["--player-compact-h"] == "9rem"
    assert decls("#edit [hidden]")["display"] == "none"


def test_a_pass2_card_for_a_movie_scene_links_to_the_editor_as_a_secondary_link():
    from test_frame import accent_buttons

    movie = QueueItem(
        "ch1-s001", "pass2", 5, "x.", url="/scene/ch1-s001/pass2", kind="pass2", editable=True
    )
    html = qpage([movie])
    assert len(accent_buttons(html)) == 1
    assert "<a class=btn href='/scene/ch1-s001/edit'>Edit by hand</a>" in card_of(html)
    plain = QueueItem("ch1-s002", "pass2", 5, "x.", url="/scene/ch1-s002/pass2", kind="pass2")
    assert "Edit by hand" not in qpage([plain])


def test_a_failed_scene_card_has_one_link_to_the_editor_and_it_is_the_primary():
    from test_frame import accent_buttons

    failed = QueueItem(
        "ch1-s001", "pass2", 5, "Pass 2 could not write this scene.",
        url="/scene/ch1-s001/edit", kind="pass2", editable=True,
    )  # fmt: skip
    html = qpage([failed])
    card = card_of(html)
    assert card.count("href='/scene/ch1-s001/edit'") == 1 and "Open pass 2" not in card
    assert accent_buttons(html) == ["<a class='btn p' href='/scene/ch1-s001/edit'>"]
    assert "Edit by hand" in card


def test_the_listening_room_links_a_movie_to_the_scene_editor(data, store):
    from fleet_review import pages

    movie = pages.listen_page(_view(data, store, "ch1-s001"))
    assert "<li><a href='/scene/ch1-s001/edit'>Edit in the scene editor</a></li>" in movie
    assert "draft-create" not in movie and "Start a draft" not in movie
    assert "<a href='/scene/ch1-s002/edit'>Edit in the scene editor</a>" in pages.listen_page(
        _view(data, store)
    ), "ADR 0136: in-engine scenes have the editor too"


def test_the_listening_room_links_no_editor_for_a_leftover_scene(data, store):
    import dataclasses

    from fleet_review import pages

    view = _view(data, store, "ch1-s001")
    left = dataclasses.replace(view, borders=dataclasses.replace(view.borders, kind="leftover"))
    assert "/edit'" not in pages.listen_page(left), "the editor answers 404 for a leftover"
