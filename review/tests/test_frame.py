from cssfacts import contrast as _contrast
from cssfacts import themes as _themes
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


def accent_buttons(html: str) -> list[str]:
    """Every button or link the CSS fills with the accent (final review I1): class `p` (`.btn.p`, `button.p`) or the
    older `primary` (`button.primary`), however the class attribute is quoted."""
    import re

    out = []
    for tag in re.finditer(r"<(button|a)\b([^>]*)>", html):
        m = re.search(r"""class=(?:'([^']*)'|"([^"]*)"|([^\s>]+))""", tag.group(2))
        classes = set((m.group(1) or m.group(2) or m.group(3)).split()) if m else set()
        if classes & {"p", "primary"}:
            out.append(tag.group(0))
    return out


def test_accent_buttons_counts_every_accent_fill():
    html = "<button id=a class=primary>x</button><a class='btn p' href=x>y</a><button class=p>z</button>"
    assert len(accent_buttons(html + "<button class=btn>n</button><b class=p>no</b>")) == 3


def test_the_header_reason_always_sits_under_the_actions_and_the_rail_never_scrolls_sideways():
    # UI review I-1, I-3: the rail's one column may shrink below its widest control; the reason takes its own row
    from fleet_review.pages import asset

    css = asset("review.css").decode()
    frame_css = css[css.index("/* ---- page frame (ADR 0083)") :]
    rail = frame_css[frame_css.index(".rail {") :]
    assert "grid-template-columns: minmax(0, 1fr)" in rail[: rail.index("}")]
    assert ".rail select" in frame_css and "max-width: 100%" in frame_css
    why = frame_css[frame_css.index(".phead .why {") :]
    assert "flex: 1 0 100%" in why[: why.index("}")]


def test_to_do_pills_are_not_the_accent_and_differ_from_problem_pills():
    # final re-review N2: the accent is for the primary action and the focus ring only (spec), and a problem pill
    # (red) must read differently from a to-do pill at a glance, in both themes, each 4.5:1 or better on the paper
    import colorsys
    import re

    from fleet_review.pages import asset

    css = asset("review.css").decode()
    token = {
        kind: re.search(rf"\.pill\.{kind} {{ color: var\(--([a-z0-9-]+)\); }}", css).group(1)
        for kind in ("todo", "bad")
    }
    assert token["todo"] != "accent"
    for name, t in _themes().items():
        todo, bad = t[token["todo"]], t[token["bad"]]
        assert _contrast(todo, t["paper"]) >= 4.5, (name, todo)
        assert _contrast(bad, t["paper"]) >= 4.5, (name, bad)
        _, _, sat = colorsys.rgb_to_hls(*(int(todo[i : i + 2], 16) / 255 for i in (1, 3, 5)))
        assert sat < 0.3, f"{name}: the to-do pill {todo} is a hue, not a neutral"


def test_every_status_pill_and_the_muted_text_pass_aa_on_paper_and_raised():
    # ADR 0088's build note: the mockups flagged the done pill at ~4.4:1. review.css's --done has been #386f44 since
    # #166: 5.19:1 on --paper (#f3efe6) and 5.57:1 on --raised (#faf7f0). Every pill and the muted reasons beside
    # the names page's buttons stay at 4.5:1 or better, in both themes.
    import re

    from fleet_review.pages import asset

    css = asset("review.css").decode()
    for name, t in _themes().items():
        for kind in ("todo", "ok", "bad", "stale"):
            tok = re.search(rf"\.pill\.{kind} {{ color: var\(--([a-z0-9-]+)\); }}", css).group(1)
            for bg in ("paper", "raised"):
                assert _contrast(t[tok], t[bg]) >= 4.5, (name, kind, bg, t[tok])
        for bg in ("paper", "raised"):
            assert _contrast(t["muted"], t[bg]) >= 4.5, (name, "muted", bg)


def test_field_edge_meets_3_to_1_on_paper_and_raised_in_both_themes():
    # ADR 0089 (WCAG 1.4.11): the border of a control is a graphical object and needs 3:1. --rule-soft stays quiet
    # for dividers; --field-edge is light #857d70 (3.80 on raised, 3.54 on paper) and dark #7a7263 (3.50 / 3.84).
    for name, t in _themes().items():
        assert "field-edge" in t, name
        for bg in ("paper", "raised"):
            assert _contrast(t["field-edge"], t[bg]) >= 3.0, (name, bg, t["field-edge"])


def test_every_rule_that_borders_a_text_field_uses_field_edge():
    # ADR 0089: any rule whose selector ends in an input/textarea/select-like control and sets a `border:` uses the
    # control-edge token, never the divider token.
    import re

    from fleet_review.pages import asset

    css = asset("review.css").decode()
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    checked = 0
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        parts = [p.strip() for p in sel.split(",")]
        if not any(
            re.search(r"(^|[\s.])(input|textarea)\b|\.field\b|\.box\b|\.forms\b", p) for p in parts
        ):
            continue
        m = re.search(r"(?<![-\w])border:\s*1px solid var\(--([a-z-]+)\)", body)
        if not m:
            continue
        checked += 1
        assert m.group(1) == "field-edge", (sel.strip(), m.group(1))
    assert checked >= 4  # ADR 0092 dropped .bible input.label: the global field box covers it


def test_the_bible_progress_has_clear_space_above_the_work_card():
    # ADR 0092 final review: flush under the 6px bar, the card's 3px accent rule read as an accent-filled bar even at
    # "0 of 5"; the progress block before the bible keeps at least --space-4 below it.
    import re

    from fleet_review.pages import asset

    css = re.sub(r"/\*.*?\*/", "", asset("review.css").decode(), flags=re.DOTALL)
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    gaps = [
        m.group(1)
        for sel, body in rules
        if any(re.fullmatch(r"\.progress:has\(~ \.bible\)", p.strip()) for p in sel.split(","))
        for m in [re.search(r"margin-bottom:\s*var\(--space-(\d)\)", body)]
        if m
    ]
    assert gaps and int(gaps[-1]) >= 4, gaps


def test_under_900_px_the_work_comes_before_the_rail():
    # ADR 0084: header, then the work, then the rail; the header stays one column
    from fleet_review.pages import asset

    css = asset("review.css").decode()
    narrow = css[
        css.index("@media (max-width: 900px)", css.index("/* ---- page frame (ADR 0083)")) :
    ]
    narrow = narrow[: narrow.index("\n}\n")]
    assert "order: -1" not in narrow
    assert ".phead { grid-template-columns: 1fr; }" in narrow and "text-align: left" in narrow


THEMED = {  # ADR 0047/0089 values, unchanged by the move to light-dark() (ADR 0091): (light, dark)
    "paper": ("#f3efe6", "#17150f"),
    "raised": ("#faf7f0", "#211e17"),
    "ink": ("#141414", "#f3efe6"),
    "ink-soft": ("#26241f", "#ddd6c8"),
    "muted": ("#5c574f", "#a59d8f"),
    "accent": ("#b83a14", "#f2794a"),
    "on-accent": ("#ffffff", "#17150f"),
    "rule": ("#141414", "#f3efe6"),
    "rule-soft": ("#d8d1c2", "#3a352b"),
    "field-edge": ("#857d70", "#7a7263"),
    "conflict": ("#c2362f", "#ef6b5f"),
    "on-conflict": ("#ffffff", "#17150f"),
    "event": ("#96560f", "#e0a050"),
    "stale": ("#7a5b9e", "#b8a0e0"),
    "done": ("#386f44", "#7cc68e"),
}


def test_theme_tokens_are_light_dark_pairs_in_one_place():
    # ADR 0091: one value pair per token, so a box with color-scheme: dark shows the dark theme beside a light one
    import re

    from cssfacts import css, root_block

    assert "prefers-color-scheme: dark" not in css()
    for name, pair in THEMED.items():
        m = re.search(
            rf"--{name}:\s*light-dark\((#[0-9a-fA-F]{{6}}),\s*(#[0-9a-fA-F]{{6}})\)", root_block()
        )
        assert m and (m.group(1).lower(), m.group(2).lower()) == pair, (name, m and m.groups())


def test_step_minus_2_is_the_one_small_text_size():
    from cssfacts import root_block

    assert "--step--2: 0.82rem;" in root_block()


def test_event_replaces_neighbour_and_low_is_gone():
    import re

    from cssfacts import css

    assert not re.search(r"--neighbour\b|--low\b", css())
    assert "var(--event)" in css()


STAGE_BACKS = ("fleet-stage", "fleet-stage-2")


def test_stage_button_edge_meets_3_to_1():
    # census failure 1: --fleet-line on the stage, 1.48:1; --fleet-dim is about 6:1 (spec, Buttons)
    from cssfacts import decls

    assert decls(".stage button")["border-color"] == "var(--fleet-dim)"
    t = _themes()["light"]
    for bg in STAGE_BACKS:
        assert _contrast(t["fleet-dim"], t[bg]) >= 3.0, bg


def test_unpicked_frame_tile_edge_meets_3_to_1():
    # census failure 2: the old tile's 2px --fleet-line edge, 1.48:1. ADR 0092: the frame tile sits on the stage and
    # its frame's edge is --fleet-dim, 3:1 there in both themes.
    from cssfacts import css, decls

    assert decls(".tframe")["border"] == "1px solid var(--fleet-dim)"
    assert "figure.cand" not in css()  # the old candidate tile is gone
    for name in ("light", "dark"):
        t = _themes()[name]
        for bg in STAGE_BACKS:
            assert _contrast(t["fleet-dim"], t[bg]) >= 3.0, (name, bg)


def test_segment_dividers_meet_3_to_1():
    # census failure 3: --rule-soft dividers, 1.32:1
    from cssfacts import decls

    assert decls(".seg button")["border-right"] == "1px solid var(--field-edge)"


def test_image_buttons_have_no_edge_of_their_own():
    # census failure 4: a --rule-soft edge, 1.42:1; the frame's container gives the edge (spec, Buttons)
    from cssfacts import decls

    assert decls(".speaker-card button.thumb")["border"] == "0"
    assert decls(".tframe .thumb")["border"] == "0"  # the frame tile's image (ADR 0092)


def test_view_large_is_a_readable_stage_button():
    # census failure 5: "view large" took button.thumb's line-height 0 and the --ink text on the stage, 1.04:1.
    # ADR 0092: it is a plain stage button (button.view-large, no .thumb), so it keeps the button's line-height.
    import re

    from cssfacts import css, decls

    assert not re.search(r"\.thumb\.view-large|\.view-large[^{]*\{[^}]*line-height:\s*0", css())
    assert decls("button")["font"] == "600 var(--step--1) / 1.2 var(--font-text)"
    assert decls("button")["min-height"] == "40px"
    d = decls(".stage button")
    assert d["color"] == "var(--fleet-ink)" and d["border-color"] == "var(--fleet-dim)"
    t = _themes()["light"]
    assert _contrast(t["fleet-ink"], t["fleet-stage-2"]) >= 4.5


def test_moved_on_the_stage_reads_at_4_5():
    # census failure 6: --accent on the stage, 3.08:1
    from cssfacts import decls

    d = decls(".moved")
    assert (
        d["color"] == "var(--fleet-ink)"
        and d["font-weight"] == "600"
        and d["font-size"] == "var(--step--2)"
    )
    t = _themes()["light"]
    assert _contrast(t["fleet-ink"], t["fleet-stage"]) >= 4.5


def test_error_toast_text_meets_4_5_in_both_themes():
    # census failure 7: #fff on the dark theme's --conflict, 3.03:1
    from cssfacts import decls

    d = decls("#toast.error")
    assert d["color"] == "var(--on-conflict)" and d["background"] == "var(--conflict)"
    for name, t in _themes().items():
        assert _contrast(t["on-conflict"], t["conflict"]) >= 4.5, name


def test_every_page_has_one_toast_and_loads_its_timing_before_review_js():
    from fleet_review.pages import _page, assets

    html = _page("t", "<p>b</p>")
    assert "<div id=toast class=toast role=status aria-live=polite></div>" in html
    assert html.index("/static/toast-plan.js") < html.index("/static/review.js")
    assert "toast-plan.js" in assets()
    assert html.index("/static/borders-plan.js") < html.index("/static/review.js")
    assert "borders-plan.js" in assets()


def test_a_problem_on_the_stage_has_its_own_token():
    # ADR 0091: --conflict is dark on the dark stage; the stage's own red is 4.5:1 on both stage fills
    from cssfacts import decls

    t = _themes()["light"]
    assert t["fleet-conflict"] == "#ef6b5f"
    for bg in STAGE_BACKS:
        assert _contrast(t["fleet-conflict"], t[bg]) >= 4.5, bg
    assert decls(".stage .pill.bad")["color"] == "var(--fleet-conflict)"


def test_the_bible_breakpoint_has_no_width_where_both_layouts_apply():
    # ADR 0092: two tile columns under 44rem, four from 44rem. min-width and max-width at the same length both match
    # at exactly that width (704px), so the narrow rules use the strict range form.
    import re

    from cssfacts import css

    text = css()
    assert "@media (min-width: 44rem)" in text
    assert not re.search(r"max-width:\s*44rem", text)
    # only the header's: the tile row has one layout at every width (Task 7)
    assert text.count("@media (width < 44rem)") == 1
