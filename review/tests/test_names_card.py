"""The names card (ADR 0088): the next name to decide, one question at a time. Invented names and lines only."""

import re

from fleet_review.namecands import row_id
from test_names import ROWS, write_table
from test_names_app import _add_joker, _post, app_data, client  # noqa: F401  (fixtures)

PELL = {"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"}


def _card(page: str) -> str:
    return page.split("<section id=card")[1].split("</section>")[0]


def _step(card: str, step: str) -> str:
    return card.split(f"<div class=step data-step={step}")[1].split("<div class=step data-step=")[0]


def test_the_card_holds_the_next_name_and_opens_at_step_one(client):  # noqa: F811
    card = _card(client.get("/names").text)
    assert "data-card-speaker='Pell'" in card and "To decide &middot; 1 of 1</p>" in card
    assert (
        "data-steps='kind box when'" in card
    )  # no other spelling of "Pell" in the script: no step 2
    assert "<div class=step data-step=kind>" in card
    assert (
        "<div class=step data-step=box hidden>" in card
        and "<div class=step data-step=when hidden>" in card
    )
    assert "<h2 id=card-name class=card-name>Pell</h2>" in card


def test_step_one_lights_the_current_kind_and_says_why(client):  # noqa: F811
    kind = _step(_card(client.get("/names").text), "kind")
    assert (
        "<div class=seg role=group aria-label='Name or label' data-decision>"
        "<button type=button class=ans data-answer=name aria-pressed=true data-saved>A name: hide it until it's "
        "revealed</button><button type=button class=ans data-answer=role aria-pressed=false>A label: show it "
        "from the start</button></div>"
    ) in kind
    assert "Why we ask: names stay hidden until a line reveals them" in kind
    assert "Each answer saves" not in kind and "Now: a name" not in kind and "btn ans p" not in kind


def test_every_pressed_card_answer_is_marked_saved(client):  # noqa: F811
    # ADR 0091 rule 4 / design-check rule 5: a pressed option in a decision group is a saved answer, never a preset
    card = _card(client.get("/names").text)
    groups = re.findall(r"<div class=seg role=group[^>]*data-decision>(.*?)</div>", card)
    assert groups
    for g in groups:
        for b in re.findall(r"<button[^>]*>", g):
            assert ("aria-pressed=true" in b) == ("data-saved" in b), b


def test_the_box_step_keeps_no_consequence_line(client):  # noqa: F811
    box = _step(_card(client.get("/names").text), "box")
    assert (
        "data-answer=box>Keep &ldquo;Pell&rdquo;</button><span class=reason id=card-box-why hidden></span>"
        in box
    )
    assert "Enter does the same" not in box


def test_step_one_gives_the_role_proposal_as_its_reason(app_data, client):  # noqa: F811
    bram = {"scene": "e01_008_001", "order": 6, "text": "Mind the rope.", "speakerName": "Bram"}
    write_table(app_data, ROWS + [PELL, bram])
    card = _card(client.get(f"/names?decide={row_id('Bram')}").text)
    assert "data-card-speaker='Bram'" in card and "To decide &middot; 2 of 2</p>" in card
    assert "the text box shows &ldquo;Bram&rdquo; from their first line" in _step(card, "kind")


def test_step_two_shows_only_for_another_spelling_with_its_count_and_example(app_data, client):  # noqa: F811
    more = {"scene": "e01_008_001", "order": 6, "text": "We need more rope.", "speakerName": "More"}
    write_table(app_data, ROWS + [PELL, more])
    card = _card(client.get(f"/names?decide={row_id('More')}").text)
    assert "data-steps='kind case box when'" in card
    case = _step(card, "case")
    assert (
        "&ldquo;more&rdquo; is also an everyday word. Treat only &ldquo;More&rdquo; with a capital"
        in case
    )
    assert (
        "turns up in lowercase in <b>1 line</b>" in case
        and "e.g. &ldquo;We need more rope.&rdquo;" in case
    )
    # an undecided name has no saved answer to show: "No, any spelling" is the default, not a saved value
    assert "aria-pressed=true" not in case and "data-saved" not in case
    assert "data-answer=no aria-pressed=false>No, any spelling</button>" in case


def test_the_case_step_presses_no_only_with_a_saved_exact_case_key():
    from fleet_review.pages import _card_step

    row = {
        "name": "More",
        "box": "More",
        "lowercase": {"word": "more", "count": 1, "example": "more"},
    }
    keyless = _card_step(row, "case")
    assert "aria-pressed=true" not in keyless and "data-saved" not in keyless
    decided = _card_step({**row, "exact_case": False, "unset": False}, "case")
    assert "data-answer=no aria-pressed=true data-saved>" in decided
    yes = _card_step({**row, "exact_case": True, "unset": True}, "case")
    assert "data-answer=yes aria-pressed=true data-saved>" in yes


def test_step_three_is_the_box_field_with_its_keep_button(client):  # noqa: F811
    box = _step(_card(client.get("/names").text), "box")
    assert "<input id=card-box class=field maxlength=200 value='Pell'>" in box
    assert (
        "data-answer=box>Keep &ldquo;Pell&rdquo;</button><span class=reason id=card-box-why hidden></span>"
        in box
    )
    assert "class='linkish back'>&larr; Back</button>" in box


def test_step_four_picks_nothing_and_says_why_from_this_line_waits(client):  # noqa: F811
    when = _step(_card(client.get("/names").text), "when")
    assert "type=radio" in when and " checked" not in when
    assert (
        "data-answer=pick disabled>From this line</button><span class=reason>Pick a line above first.</span>"
        in when
    )
    assert "data-answer=wait>Not in the lines loaded yet</button>" in when
    assert "data-answer=never>Never: never named</button>" in when
    assert "Other spellings&hellip;</button>" in when and "id=card-forms-t" in when


def test_step_four_follows_the_saved_exact_case(app_data, client, store):  # noqa: F811
    # Review Focus 5: step 2's "Yes" turns on ADR 0087's strict finder, so step 4's lines change after the save
    write_table(app_data, ROWS + [PELL,
        {"scene": "e01_008_001", "order": 6, "text": "More soldiers arrive!", "speakerName": "Tamsin"},
        {"scene": "e01_008_001", "order": 7, "text": "We need more rope.", "speakerName": "More"}])  # fmt: skip
    url = f"/names?decide={row_id('More')}"
    assert "data-order='6'" in _step(
        _card(client.get(url).text), "when"
    )  # any case: the sentence start counts
    r = _post(client, store, action="edit", speaker="More", box="More", forms=[], exact_case=True)
    assert r.status_code == 200, r.text
    card = _card(client.get(url).text)
    assert "data-answer=yes aria-pressed=true data-saved>" in _step(
        card, "case"
    )  # Back shows the saved answer
    when = _step(card, "when")
    assert (
        "data-order='6'" not in when and "data-order='7'" in when
    )  # marked: only their first line is left


def test_the_protagonist_s_card_asks_only_from_which_line_and_can_wait(app_data, client, store):  # noqa: F811
    # Review Focus 3
    _add_joker(store)
    joker = {"scene": "e01_007_001", "order": 3, "text": "Lamps again.", "speakerName": "Joker"}
    write_table(app_data, ROWS + [PELL, joker])
    card = _card(client.get(f"/names?decide={row_id('Joker')}").text)
    assert (
        "data-steps='when'" in card and "data-answer=role" not in card and "id=card-box" not in card
    )
    assert "the protagonist&#x27;s forms are fixed: &lt;HERO_NAME&gt;" in card
    assert "Other spellings" not in card and "class='linkish back'" not in card
    assert _post(client, store, action="wait", speaker="Joker").status_code == 200
    assert "data-card-speaker='Joker'" not in client.get("/names").text


def test_nothing_to_decide_shrinks_the_card_to_one_line_with_the_waiting_link(client, store):  # noqa: F811
    assert _post(client, store, action="wait", speaker="Pell").status_code == 200
    page = client.get("/names").text
    card = _card(page)
    assert "Nothing to decide." in card and "data-steps" not in card
    assert "<a href='/names?filter=waiting#names-list'>1 name waiting for later lines</a>" in card
    assert "<span class='pill ok'>nothing to decide</span>" in page.split("<div class=work>")[0]
    assert _post(client, store, action="decide", speaker="Pell", known_from=None).status_code == 200
    assert "waiting for later lines</a>" not in _card(client.get("/names").text)


def test_a_returned_name_is_back_on_the_card_with_its_reason(app_data, client, store):  # noqa: F811
    # Review Focus 4
    assert (
        _post(client, store, action="wait", speaker="Pell").status_code == 200
    )  # said once: "Thank you, Pell."
    again = {"scene": "e01_008_001", "order": 6, "text": "Pell, the oars.", "speakerName": "Tamsin"}
    write_table(app_data, ROWS + [PELL, again])
    card = _card(client.get("/names").text)
    assert "data-card-speaker='Pell'" in card
    assert (
        "Back from waiting: 2 lines in the loaded script now say &ldquo;Pell&rdquo; as a name."
        in card
    )


def test_the_header_has_no_primary_and_counts_the_card(client):  # noqa: F811
    head = client.get("/names").text.split("<div class=work>")[0]
    assert "btn p" not in head and "next-undecided" not in head
    assert "<span class='pill todo'>1 to decide</span>" in head
    assert "<span>3 need a look</span>" in head and "speakers" not in head


def test_decide_only_picks_a_name_that_is_on_the_card(client):  # noqa: F811
    for url in ("/names?decide=sp-nope", f"/names?decide={row_id('Tamsin')}"):
        assert "data-card-speaker='Pell'" in _card(client.get(url).text), url
