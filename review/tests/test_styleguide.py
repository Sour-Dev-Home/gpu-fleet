"""/styleguide (ADR 0091): demo only, behind the token, every canonical kind in both themes, and the drift data."""

import json
import re

from conftest import BASE, PORT, TOKEN
from fastapi.testclient import TestClient
from fleet_review import styleguide
from fleet_review.app import create_app
from fleet_review.media import Media


def _app(data, store, **kw):
    return create_app(
        data, TOKEN, PORT, store=store, media=Media(data, run=lambda argv: None), **kw
    )


def _client(data, store, **kw):
    c = TestClient(_app(data, store, **kw), base_url=BASE, raise_server_exceptions=False)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    return c


def test_styleguide_is_not_served_by_default(data, store):
    assert _client(data, store).get("/styleguide").status_code == 404


def test_styleguide_is_served_when_asked_and_only_with_the_token(data, store):
    assert _client(data, store, styleguide=True).get("/styleguide").status_code == 200
    assert (
        TestClient(_app(data, store, styleguide=True), base_url=BASE).get("/styleguide").status_code
        == 403
    )


def test_only_the_demo_asks_for_the_styleguide(tmp_path, data, monkeypatch):
    import uvicorn
    from fleet_review import app as app_module
    from fleet_review import cli

    seen: dict = {}
    monkeypatch.setattr(
        cli, "build_demo", lambda d: (d / "table").mkdir(parents=True, exist_ok=True)
    )
    monkeypatch.setattr(
        Media, "build_proxies_in_background", lambda self, jobs, on_error=None: None
    )
    monkeypatch.setattr(app_module, "create_app", lambda *a, **kw: seen.update(kw) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    assert cli.main(["demo", "--data", str(tmp_path / "demo"), "--no-browser"]) == 0
    assert seen["styleguide"] is True
    assert cli.main(["serve", "--data", str(data), "--no-browser"]) == 0
    assert seen["styleguide"] is False


def test_the_inventory_shows_every_canonical_kind_in_both_themes():
    html = styleguide.page()
    for title in styleguide.SECTIONS:
        assert f">{title}</h2>" in html, title
    for mark in (
        "btn p",
        "class=btn ",
        "class=seg ",
        "class=linkish",
        "class=thumb",
        "pill todo",
        "pill ok",
        "pill bad",
        "pill stale",
        "field-large",
        "class=lrow",
        "aria-current=true",
        "card-rule needs",
        "ref-panel",
        "class=stage",
        "note conflict",
        "note stale",
        "note plain",
        "p class=empty",
        "details class=how",
        "class=sect",
        "row-title",
        "toast show has-undo",
        "toast show error",
        "class=dirty",
        "field-error",
        "class=moved",
        "type=checkbox",
        "type=radio",
        "type=range",
    ):
        assert mark in html, mark
    assert (
        html.count("class='sg-theme light'")
        == html.count("class='sg-theme dark'")
        == len(styleguide.SECTIONS)
    )


def test_the_inventory_shows_the_usage_ring_calm_and_near_the_limit():  # ADR 0111
    html = styleguide.page()
    assert ">Usage ring (ADR 0111)" in html
    assert (
        html.count("<figure class=near>") == 2 and "near the limit, resets" in html
    )  # light and dark
    assert "<div class=stage><div class=pl-use><figure><svg" in html


def test_a_problem_pill_is_shown_on_the_stage():  # ADR 0091: --fleet-conflict
    html = styleguide.page()
    assert "<div class=stage><span data-sg-measure class='pill bad'>conflict</span></div>" in html
    assert ">on the stage</figcaption>" in html


def test_forced_states_and_canonical_samples_are_marked():
    html = styleguide.page()
    for s in ("hover", "focus", "active"):
        assert f"data-force={s}" in html, s
    assert "data-canon" in html and "data-sg-measure" in html


def test_every_disabled_sample_names_a_visible_reason():  # rule 3
    html = styleguide.page()
    found = re.findall(r"<(?:button|input|select|textarea)\b[^>]*\sdisabled\b[^>]*>", html)
    assert found
    for tag in found:
        rid = re.search(r"aria-describedby=([\w-]+)", tag)
        assert rid and f"id={rid.group(1)}>" in html, tag


def _decision_groups(html: str) -> list[str]:
    return re.findall(r"<div class=seg [^>]*data-decision[^>]*>.*?</div>", html)


def _unsaved_pressed(groups: list[str]) -> list[str]:
    """Pressed or checked options in decision groups that do not carry data-saved."""
    bad = []
    for g in groups:
        for tag in re.findall(r"<(?:button|input)\b[^>]*>", g):
            if ("aria-pressed=true" in tag or " checked" in tag) and "data-saved" not in tag:
                bad.append(tag)
    return bad


def test_no_decision_sample_is_pre_selected():  # rule 4: only a saved answer shows as pressed
    groups = _decision_groups(styleguide.page())
    assert groups
    assert _unsaved_pressed(groups) == []
    assert any("aria-pressed=true" not in g for g in groups)  # the empty start
    assert any("data-saved" in g for g in groups)  # the saved answer
    assert styleguide.page().count("data-saved") == sum(g.count("data-saved") for g in groups)


def test_a_pre_selected_decision_option_is_caught():
    bad = "<div class=seg role=group data-decision><button aria-pressed=true>A</button></div>"
    assert _unsaved_pressed(_decision_groups(bad)) != []


def test_ids_are_unique_on_the_page():
    ids = re.findall(r"\bid=([\w-]+)", styleguide.page())
    assert len(ids) == len(set(ids))
    assert ids.count("toast") == 1  # the page's own toast; the samples never reuse it


def _drift_data(html: str):
    return json.loads(
        re.search(
            r"<script type=application/json id=sg-drift>(.*?)</script>", html, re.DOTALL
        ).group(1)
    )


def test_the_drift_section_shows_each_open_case_and_carries_it_as_data(monkeypatch):
    d = styleguide.Drift(
        "D99",
        "queue",
        "an invented case",
        (".x-today",),
        ("size",),
        "<span class=x-today>a</span>",
        "<span>b</span>",
    )
    monkeypatch.setattr(styleguide, "DRIFT", (d,))
    html = styleguide.page()
    assert (
        ">D99 <span>queue · an invented case</span></p>" in html
        and "<span class=x-today>a</span>" in html
    )
    assert _drift_data(html) == [{"id": "D99", "selectors": [".x-today"], "rules": ["size"]}]


def test_no_drift_left_says_so(monkeypatch):
    monkeypatch.setattr(styleguide, "DRIFT", ())
    html = styleguide.page()
    assert "<p class=empty>No drift left.</p>" in html and _drift_data(html) == []


def test_drift_cases_are_unique_known_and_checked_ones_name_selectors():
    ids = [d.id for d in styleguide.DRIFT]
    assert len(ids) == len(set(ids))
    for d in styleguide.DRIFT:
        assert set(d.rules) <= set(styleguide.RULES), d.id
        assert d.selectors or not d.rules, d.id
        assert " disabled" not in d.today, (
            d.id
        )  # a drift sample never shows a disabled control without its reason


def test_drift_lists_the_page_rules_task_3_left_non_canonical():  # addendum C
    by_id = {d.id: set(d.selectors) for d in styleguide.DRIFT}
    assert {
        ".nrow .fields input.box:focus",
        ".nrow .fields textarea.forms:focus",
        ".ncard .field:focus",
    } <= by_id["D18"]
    assert {
        "ul.todo a:hover",
        ".nrow .open-row:hover:not(:disabled)",
        ".cand .play:hover:not(:disabled)",
    } <= by_id["D7"]
    assert ".filters input[type=search]" in by_id["D1"]


def test_the_rebuilt_listening_room_has_no_drift_left():  # ADR 0093
    # the room's rows and back link are canonical now: D19 and D20 keep only the pages still drifting
    assert not [d.id for d in styleguide.DRIFT if "listen" in d.page]
    assert not [d.id for d in styleguide.DRIFT if any(".entry-row" in s for s in d.selectors)]
    by_id = {d.id: d for d in styleguide.DRIFT}
    assert (
        "D19" not in by_id and "D10" not in by_id
    )  # History rebuilt (ADR 0093): no live accent bar, no kind chips
    assert by_id["D20"].page == "names"


def test_the_inventory_has_the_progress_posbar_and_leftover_player():  # ADR 0092
    html = styleguide.page()
    for title in ("Progress bar", "Chapter-position bar", "Leftover player"):
        assert f"sect>{title} <span>" in html, title
    for mark in (
        "class=progress-bar role=progressbar",
        "aria-valuenow=12 aria-valuemax=21",
        "class=posbar role=img",
        "class=leftover",
        "class=posbar-time",
        "class=lplayer",
        "<video controls preload=metadata",
        "class='qcard card-rule needs'",
    ):
        assert mark in html, mark
    for sample in re.findall(r"<[^>]*(?:progress-bar|class=posbar |class=lplayer)[^>]*>", html):
        assert "data-sg-measure" in sample, sample


def _row_html(html: str, title: str) -> str:
    """The first (light column) inventory row titled `title`, up to the next row."""
    return next(p for p in html.split("<div class=sg-row>") if f"sect>{title} <span>" in p)


def test_the_inventory_has_the_frame_tile_in_four_states_on_the_stage():  # ADR 0092, Task 3
    html = styleguide.page()
    assert "sect>Frame tile <span>figure.tile</span>" in html
    row = _row_html(html, "Frame tile")
    cells = row.split("<figure class=sg-cell>")[1:]
    assert len(cells) == 4
    for cell in cells:
        assert "<div class=stage><figure class=tile " in cell, cell
        assert "<div class=tframe><button type=button class=thumb " in cell
        assert "<div class=trow>" in cell and "class=tsplit-toggle" in cell
    states = ['data-m=""', "data-m=keep", "data-m=drop", "data-split"]
    for cell, state in zip(cells, states, strict=True):
        assert state in cell, state
    assert (
        "Suggested: keep" in cells[0] and "aria-pressed=true" not in cells[0]
    )  # rule 4: nothing pressed
    for cell, answer in ((cells[1], "keep"), (cells[2], "drop")):  # a saved answer, from the server
        assert f"aria-pressed=true data-saved data-answer={answer}" in cell
    assert "class=tsplit-toggle aria-pressed=true" in cells[3]
    assert "class='pill stale tsplit'>Splits off</span>" in cells[3]
    assert row.count("data-sg-measure") == 1 and row.count("data-canon") == 1
    assert "data-canon><div class=stage><figure class=tile data-sg-measure" in cells[0]


def test_the_inventory_has_the_row_button_and_the_strip_block():  # ADR 0093 amends 0091 rule 10
    html = styleguide.page()
    row = _row_html(html, "Row button")
    assert "sect>Row button <span>.rowbtn</span>" in html
    assert "data-canon" in row and "class=rowbtn data-sg-measure" in row
    strip = _row_html(html, "Strip block")
    for state in ("new", "done", "conflict", "leftover", "skipped"):
        assert f"class='sb {state}'" in strip, state
    assert "aria-current=true" in strip and "class=cstrip" in strip


def test_row_buttons_share_one_box_and_the_strip_takes_vertical_pans():
    from cssfacts import decls

    box = decls(".rowbtn")
    assert box["min-height"] == "44px" and box["padding"] == "var(--space-2) var(--space-3)"
    assert box["border-radius"] == "0"
    assert "touch-action" not in decls(".cstrip")
    assert "var(--done)" in decls(".sb.muted")["background"]


def test_the_inventory_has_the_keep_circle():  # ADR 0092, Task 3
    html = styleguide.page()
    assert "sect>Keep circle <span>.gp</span>" in html
    row = _row_html(html, "Keep circle")
    assert "data-m=keep" in row and row.count("data-sg-measure") == 1
    svg = "<svg class=gp viewBox='0 0 160 90' preserveAspectRatio=none aria-hidden=true focusable=false"
    for mark in (
        f"{svg} data-sg-measure>",
        "<path class=gp-halo pathLength=1 d=",
        "<path class=gp-ink pathLength=1 d=",
    ):
        assert mark in row, mark
    assert "vector-effect" not in html  # it cut the stroke short on wide tiles


def test_frame_tile_and_keep_circle_css():  # ADR 0092, Task 3 (P1, P3, P10; ruling B12)
    from cssfacts import contrast, css, decls, themes

    tile = decls("figure.tile")
    assert (
        tile["display"] == "grid" and tile["grid-template-rows"] == "auto calc(2 * 1.4em) auto 40px"
    )
    # Task 7: the suggestion sits above Keep | Drop at every width, and the segment never shrinks below its content
    # (.seg clips, so a squeezed one cut "Drop" on a ~200px tile)
    assert decls(".trow")["grid-template-columns"] == "minmax(0, 1fr)"
    assert decls(".trow .seg")["min-width"] == "max-content"
    assert decls(".tsug.quiet")["visibility"] == "hidden"
    assert "cursor" not in tile
    cap = decls("figure.tile figcaption")
    assert cap["-webkit-line-clamp"] == "2" and cap["overflow"] == "hidden"
    assert decls(".tframe")["border"] == "1px solid var(--fleet-dim)"
    assert decls(".tframe")["aspect-ratio"] == "16 / 9"
    assert decls("figure.tile[data-m=keep] .tframe")["border-color"] == "transparent"
    for sel in ("figure.tile[data-m=drop] .tframe img", "figure.tile[data-split] .tframe img"):
        assert decls(sel)["opacity"] == ".45", sel
    # two classes, so it outranks .pill's inline-block (later in the file): a bare .tsplit showed the pill on every tile
    assert decls(".tframe .tsplit")["display"] == "none" and decls(".tsplit") == {}
    assert decls("figure.tile[data-split] .tsplit")["display"] == "inline-block"
    assert decls(".tsug")["color"] == "var(--fleet-dim)"
    pressed = decls("figure.tile .tsplit-toggle[aria-pressed=true]")
    assert pressed["background"] == "var(--fleet-head)" and pressed["color"] == "var(--fleet-stage)"
    assert decls("figure.tile .tsplit-toggle[hidden]")["visibility"] == "hidden"
    gp = decls(".gp path")
    assert (
        gp["stroke-dasharray"] == "1 1" and gp["stroke-dashoffset"] == "1" and gp["opacity"] == "0"
    )
    assert gp["transition"] == "stroke-dashoffset var(--dur) var(--ease-out)"
    assert decls("figure.tile[data-m=keep] .gp path") == {"stroke-dashoffset": "0", "opacity": "1"}
    assert decls(".still .gp path")["transition"] == "none"
    assert decls(".gp-ink")["stroke"] == "var(--fleet-head)"
    assert decls(".gp-halo")["stroke"] == "var(--fleet-stage)"
    assert float(decls(".gp-halo")["stroke-width"]) > float(decls(".gp-ink")["stroke-width"])
    for sel in (".gp", ".gp path", ".gp-ink", ".gp-halo", "figure.tile[data-m=keep] .gp path"):
        assert "vector-effect" not in decls(sel), sel
    assert not re.search(r"\.gp[^{]*\{[^}]*vector-effect", css())
    for theme in (
        themes().values()
    ):  # on the stage, both themes: muted text and the Splits off pill at 4.5:1
        assert contrast(theme["fleet-dim"], theme["fleet-stage"]) >= 4.5
        assert contrast(theme["fleet-stale"], theme["fleet-stage"]) >= 4.5
    assert decls(".stage .pill.stale")["color"] == "var(--fleet-stale)"
    # the inventory's own cell caption must not reach a sample's figcaption (it made the tile caption 2.47:1)
    assert (
        decls(".sg-cell figcaption") == {}
        and decls(".sg-cell > figcaption")["color"] == "var(--muted)"
    )


def test_the_names_pages_candidate_rules_are_scoped_to_the_names_page():  # audit P1/P10
    from cssfacts import decls

    assert decls(".cand") == {}  # a frame tile elsewhere never inherits cursor: pointer
    assert decls(".ncard .cand")["cursor"] == "pointer"
    assert decls(".nrow .cand")["align-items"] == "start"


def test_progress_and_position_bars_have_their_sizes_and_tokens():  # ADR 0092
    from cssfacts import css, decls

    assert decls(".progress-bar")["height"] == "6px"
    assert decls(".posbar")["height"] == "8px"
    assert decls(".progress-bar")["background"] == "var(--rule-soft)"
    assert decls(".progress-bar i")["background"] == "var(--done)"
    assert "var(--dur)" in decls(".progress-bar i")["transition"]
    assert decls(".posbar b")["min-width"] == "3px"
    assert (
        "repeating-linear-gradient(135deg, var(--ink) 0 2px"
        in decls(".posbar b.leftover")["background"]
    )
    assert decls(".qcard .acts")["gap"] == "var(--space-3)"
    assert "margin-left: auto" in css()
    assert decls(".stages")["font-weight"] == "600"
    assert decls(".moment")["color"] == "var(--ink)"


def test_drift_page_lists_name_every_page_they_reach():
    from fleet_review.styleguide import DRIFT

    pages_of = {d.id: d.page for d in DRIFT}
    assert pages_of["D7"] == "bible, names, queue"  # ul.todo a:hover reaches the bible rail
    assert "D16" not in pages_of  # the chapter page's stage labels are canonical now (ADR 0093)
    assert (
        "D5" not in pages_of
    )  # its last users, the chapter's ring and selected dot, are canonical (ADR 0093)
    assert not {".strip .ring", ".alignment .dot.sel"} & {s for d in DRIFT for s in d.selectors}
    assert "R2" not in pages_of  # the pass 2 page lost its consequence line (ADR 0093)


def test_the_inventory_has_the_compact_pinned_player():  # ADR 0101
    html = styleguide.page()
    assert "sect>Compact pinned player <span>.split.pin-player</span>" in html
    sample = re.search(r"<div class='split pin-player'[^>]*>", html)
    assert sample and "data-sg-measure" in sample.group(0)
