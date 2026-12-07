"""The canonical set in review.css (ADR 0091; spec "The canonical set"): the shared rules every page uses carry the
canonical values, every state of a canonical control can be forced for /styleguide, and the kinds no page uses yet
exist so the inventory can show them."""

import re

import pytest
from cssfacts import css, decls

FIELD = "input:is([type=text], [type=search], [type=number], :not([type]))"
NATIVES = "input:is([type=checkbox], [type=radio], [type=range])"


def test_one_single_line_control_height():
    for sel in ("button", ".btn", "select", FIELD):
        assert decls(sel)["min-height"] == "40px", sel
    assert (
        decls(".btn")["display"] == "inline-flex"
    )  # a link styled as a button centres its text in 40px


FORCED = {  # selector as written in review.css: a property it sets
    "button:is(:hover, [data-force~=hover]):not(:disabled)": "background",
    ".btn:is(:hover, [data-force~=hover])": "background",
    "button:is(:active, [data-force~=active]):not(:disabled)": "transform",
    ":is(:focus-visible, [data-force~=focus])": "outline",
    ".btn.p:is(:hover, [data-force~=hover])": "filter",
    "button.p:is(:hover, [data-force~=hover]):not(:disabled)": "filter",
    ".stage button:is(:hover, [data-force~=hover]):not(:disabled)": "border-color",
    ".linkish:is(:hover, [data-force~=hover]):not(:disabled)": "color",
    "a:is(:hover, [data-force~=hover])": "color",
}
UNFORCED = (
    "button:hover:not(:disabled)",
    ".btn:hover",
    "button:active:not(:disabled)",
    ":focus-visible",
    ".btn.p:hover",
    "button.p:hover:not(:disabled)",
    ".stage button:hover:not(:disabled)",
    ".linkish:hover:not(:disabled)",
    "a:hover",
)


@pytest.mark.parametrize(("selector", "prop"), FORCED.items())
def test_every_canonical_state_can_be_forced(selector, prop):
    assert prop in decls(selector), selector


@pytest.mark.parametrize("selector", UNFORCED)
def test_no_canonical_state_is_written_unforced(selector):
    assert decls(selector) == {}, selector  # a plain :hover would show nothing on /styleguide


def test_focus_is_the_outline_only():  # spec, Fields: the edge and the radius do not change on focus (D18)
    d = decls(":is(:focus-visible, [data-force~=focus])")
    assert d["outline"] == "2px solid var(--accent)" and "border-radius" not in d
    assert decls("textarea:focus") == {}  # was an --accent edge (accent use 12)


def test_secondary_hover_fill_is_rule_soft():  # D7
    assert (
        decls("button:is(:hover, [data-force~=hover]):not(:disabled)")["background"]
        == "var(--rule-soft)"
    )


def test_stage_button_size_and_hover_edge():  # D4
    assert decls(".stage button")["padding"] == "0.5em 0.9em"
    hover = decls(".stage button:is(:hover, [data-force~=hover]):not(:disabled)")
    assert hover["border-color"] == "var(--fleet-head)"


def test_segment_text_is_control_text_and_the_stage_has_its_own():  # D2
    assert decls(".seg button")["font"] == "600 var(--step--1) / 1.2 var(--font-text)"
    assert decls(".stage .seg")["border-color"] == "var(--fleet-dim)"
    pressed = decls(".stage .seg button[aria-pressed=true]")
    assert pressed["background"] == "var(--fleet-head)" and pressed["color"] == "var(--fleet-stage)"


@pytest.mark.parametrize(
    "selector", (".pill", ".phead .why", ".kick", ".sect", ".rail h2", ".reason")
)
def test_small_text_is_step_minus_2(selector):  # D15, D17
    d = decls(selector)
    assert "var(--step--2)" in d.get("font-size", "") + d.get("font", ""), (selector, d)


@pytest.mark.parametrize("selector", (FIELD, "textarea", "select"))
def test_one_field_box(selector):  # F1-F5, D11
    d = decls(selector)
    assert d["border"] == "1px solid var(--field-edge)", selector
    assert d["background"] == "var(--raised)" and d["padding"] == "var(--space-2) var(--space-3)", (
        selector
    )
    assert d["min-height"] == "40px", selector
    assert d["font"].endswith("var(--step--1) / 1.5 var(--font-text)"), selector


def test_select_has_no_top_margin_and_the_large_field_is_step_0():
    assert decls("select")["margin-top"] == "0"
    assert decls(".field-large")["font-size"] == "var(--step-0)"


def test_natives_take_ink_on_paper_and_head_on_the_stage():  # D13
    assert decls(NATIVES)["accent-color"] == "var(--ink)"
    assert decls(".stage " + NATIVES)["accent-color"] == "var(--fleet-head)"
    box = decls("input:is([type=checkbox], [type=radio])")
    assert box["width"] == box["height"] == "1.1rem"
    assert "accent-color" not in decls(".check input")  # was --accent


def test_not_saved_is_words_only():  # D12, rule 8
    assert decls(".dirty")["color"] == "var(--ink-soft)"
    assert decls(".dirty::before") == {}
    assert "@keyframes pulse" not in css()


def test_every_duration_comes_from_the_motion_tokens():  # rule 8: zero under prefers-reduced-motion
    for prop, value in re.findall(
        r"(?<![\w-])(transition|animation)(?:-duration)?\s*:\s*([^;}]+)", css()
    ):
        assert not re.search(r"\d(?:m?s)\b", value), (prop, value)
    assert "infinite" not in css()


NEW_KINDS = {  # selector: one declaration that makes it the canonical kind (spec tables)
    "details.how": ("border-bottom", "1px solid var(--rule-soft)"),
    "p.empty": ("color", "var(--muted)"),
    ".note.plain": ("color", "var(--ink)"),
    ".lrow": ("min-height", "44px"),
    ".lrow[aria-current=true]": ("box-shadow", "inset 3px 0 0 var(--ink)"),
    ".stage .lrow[aria-current=true]": ("box-shadow", "inset 3px 0 0 var(--fleet-head)"),
    ".ref-panel": ("border", "1px solid var(--rule-soft)"),
    ".field-error": ("color", "var(--conflict)"),
    ".stage .row-title": ("color", "var(--fleet-dim)"),
    ".toast": ("position", "fixed"),
    ".toast.error": ("color", "var(--on-conflict)"),
    ".toast.has-undo.show": ("pointer-events", "auto"),
}


@pytest.mark.parametrize(("selector", "decl"), NEW_KINDS.items())
def test_canonical_kinds_no_page_uses_yet_exist(selector, decl):
    assert decls(selector).get(decl[0]) == decl[1], (selector, decls(selector))


def test_an_undo_toast_takes_the_pointer_on_the_page_too():
    # Task 10's walk: every page's toast is `#toast`, whose `pointer-events: none` (an id) outranked
    # `.toast.has-undo.show` (three classes), so a mouse click on Undo fell through to the page
    assert decls("#toast")["pointer-events"] == "none"
    assert decls("#toast.has-undo.show").get("pointer-events") == "auto"


UNDO_HOVER = ".toast .undo:is(:hover, [data-force~=hover])"
UNDO_FOCUS = ".toast .undo:is(:focus-visible, [data-force~=focus])"


def test_undo_keeps_the_toast_text_colour_on_hover_and_focus():
    # final review: --accent on the toast's --ink fill is about 3.2:1 light and 2.4:1 dark
    assert decls(UNDO_HOVER)["color"] == "inherit"
    assert decls(UNDO_FOCUS)["outline-color"] == "currentColor"
    # the same specificity as the .linkish hover rule, so it must come after it to win
    linkish = ".linkish:is(:hover, [data-force~=hover]):not(:disabled)"
    assert css().index(UNDO_HOVER) > css().index(linkish)
