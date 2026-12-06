from fleet_review.pages import fold, frame, kbd, pill, rail_section, todo_list


def test_frame_renders_header_work_and_rail_in_order():
    html = frame(
        kicker="Chapter d1",
        title="Story bible",
        status=("todo", "draft"),
        summary="6 of 9 saved",
        primary="<button class='btn p' id=confirm>Confirm bible</button>",
        primary_why="Save the 3 cards first",
        work="<p id=w>work</p>",
        rail="<p id=r>rail</p>",
    )
    assert html.index("class=phead") < html.index("id=w") < html.index("id=r")
    assert html.count("class='btn p'") == 1 and "Save the 3 cards first" in html
    assert "class='pill todo'" in html and "Story bible" in html


def test_frame_escapes_plain_text_but_not_the_html_slots():
    html = frame(
        kicker="<k>",
        title="<t>",
        status=("plain", "<s>"),
        summary="<m>",
        primary_why="<w>",
        work="<b>work</b>",
    )
    for raw in ("<k>", "<t>", "<s>", "<m>", "<w>"):
        assert raw not in html
    assert "<b>work</b>" in html


def test_frame_without_a_rail_has_one_column():
    assert "class='cols no-rail'" in frame(
        kicker="", title="t", status=("plain", ""), summary="", work="w"
    )


def test_todo_list_links_each_item_and_says_when_empty():
    html = todo_list([("#c3", "Bram: needs placing", "1")])
    assert "href='#c3'" in html and "Bram: needs placing" in html
    assert "Nothing left to do" in todo_list([])


def test_small_blocks():
    assert pill("bad", "x<") == "<span class='pill bad'>x&lt;</span>"
    assert "<details" in fold(
        "How this page works", "<p>h</p>"
    ) and "<summary>How this page works</summary>" in fold("How this page works", "")
    assert "<h2>Keys</h2>" in rail_section("Keys", "")
    assert kbd(",") == "<kbd>,</kbd>"


def test_rail_scrolls_itself_when_taller_than_the_window():
    from fleet_review.pages import asset

    css = asset("review.css").decode()
    rail = css[css.index(".rail {") :]
    assert (
        "position: sticky" in rail[:400]
        and "overflow: auto" in rail[:400]
        and "max-height" in rail[:400]
    )
