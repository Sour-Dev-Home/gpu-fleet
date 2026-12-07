"""The names table (ADR 0088): every name as a result, filters with counts, and one Save per open row. Invented names
and lines only."""

import re

from fleet_review import names
from fleet_review.namecands import row_id
from test_names import ROWS, write_table
from test_names_app import _article, _post, app_data, client  # noqa: F401  (fixtures)

PELL = {"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"}
DISABLED = re.compile(
    r"<button[^>]*\sdisabled[^>]*>.*?</button>(<span class='?reason[^>]*>[^<]+</span>)?", re.DOTALL
)


def _detail(article: str) -> str:
    return article.split("<div class=detail")[1]


def test_the_table_has_five_columns_and_reads_as_results(client):  # noqa: F811
    page = client.get("/names").text
    assert ("<div class=nhead aria-hidden=true><span>Name</span><span>Kind</span><span>Before the reveal</span>"
            "<span>Usable from</span><span></span></div>") in page  # fmt: skip
    wren, pell = _article(page, "Wren"), _article(page, "Pell")
    assert (
        "<span class=kd>name</span><span class=box>the stranger</span><span class=when>never</span>"
        in wren
    )
    assert "<span class='when und'>to decide</span>" in pell and "in the card above" in pell


def test_needs_a_look_shows_its_reason_beside_and_looks_right_in_the_row(client):  # noqa: F811
    tam = _article(client.get("/names").text, "Tamsin")
    assert ("<span class='pill todo'>needs a look</span><span class=why>moved from the hand-written chapter file"
            "</span>") in tam  # fmt: skip
    assert "<button type=button class='btn keep-moment'>Looks right: keep it</button>" in tam


def test_the_filters_carry_their_counts(client, store):  # noqa: F811
    page = client.get("/names").text
    for key, label, n in (("all", "All", 4), ("names", "Names", 4), ("labels", "Labels", 0),
                          ("waiting", "Waiting", 0), ("look", "Needs a look", 3)):  # fmt: skip
        pressed = "true" if key == "all" else "false"
        assert (
            f"data-filter={key} aria-pressed={pressed}>{label} <span class=n>{n}</span></button>"
            in page
        ), key
    _post(client, store, action="wait", speaker="Pell")
    assert (
        "data-filter=waiting aria-pressed=false>Waiting <span class=n>1</span>"
        in client.get("/names").text
    )


def test_an_open_row_shows_every_field_with_its_label_and_one_save(client):  # noqa: F811
    d = _detail(_article(client.get("/names").text, "Wren"))
    labels = re.findall(r"<(?:span class=lbl|label for='[^']+')>([^<]+)</", d)
    assert labels == ["Kind", "Before the reveal", "Other spellings", "Capital only", "Usable from"]
    rid = re.match(r" hidden id='([^']+)-d'>", d).group(1)
    assert (f"<button type=button class='btn p save-edit' aria-describedby='{rid}-save-why' disabled>Save changes"
            f"</button><span class='reason dirty' id='{rid}-save-why'>No changes</span>") in d  # fmt: skip
    fields = d.split("<div class=fields>")[1].split("<div class=decide>")[0]
    assert "<span hidden" not in fields and "<label hidden" not in fields


def test_capital_only_says_why_it_is_off_or_gives_the_count(app_data, client):  # noqa: F811
    more = {"scene": "e01_008_001", "order": 6, "text": "We need more rope.", "speakerName": "More"}
    write_table(app_data, ROWS + [PELL, more])
    page = client.get("/names").text
    wren = _detail(_article(page, "Wren"))
    rid = re.match(r" hidden id='([^']+)-d'>", wren).group(1)
    # off: the reason is linked (rule 3, ADR 0091); on: the count stays in the label, nothing to describe
    assert (f"<input type=checkbox class=exact-case aria-describedby='{rid}-exact-why' disabled> <span class=reason "
            f"id='{rid}-exact-why'>Not needed: &ldquo;wren&rdquo; is not an everyday word in the script (0 lines)."
            "</span>") in wren  # fmt: skip
    assert ("<input type=checkbox class=exact-case> <span class=reason id='"
            in _detail(_article(page, "More")))  # fmt: skip
    assert "&ldquo;more&rdquo; turns up in 1 line" in _detail(_article(page, "More"))


def test_a_waiting_row_offers_decide_now_and_a_line_and_a_decision_ends_the_wait(client, store):  # noqa: F811
    # Review Focus 1
    _post(client, store, action="wait", speaker="Pell")
    pell = _article(client.get("/names").text, "Pell")
    assert (
        "data-group='waiting'" in pell and "<span class=when>waiting for later lines</span>" in pell
    )
    assert ("<button type=button class='btn unwait'>Decide now</button><span class=reason>puts it back on the "
            "card</span>") in pell  # fmt: skip
    assert "class='linkish choose'" in pell
    r = _post(
        client,
        store,
        action="decide",
        speaker="Pell",
        known_from={"event": "e01_008_001", "order": 5},
    )
    assert r.status_code == 200, r.text
    row = next(x for x in names.current(store)[0]["speakers"] if x["speaker"] == "Pell")
    assert "waiting" not in row and row["known_from"] == {"event": "e01_008_001", "order": 5}


def test_decide_now_puts_a_waiting_name_back_on_the_card(client, store):  # noqa: F811
    _post(client, store, action="wait", speaker="Pell")
    assert _post(client, store, action="unwait", speaker="Pell").status_code == 200
    page = client.get("/names").text
    assert "data-group='card'" in _article(page, "Pell") and "data-card-speaker='Pell'" in page


def test_back_to_undecided_saves_through_undecide_and_the_name_goes_to_the_card(client, store):  # noqa: F811
    tam = _detail(_article(client.get("/names").text, "Tamsin"))
    assert (
        "<button type=button class='linkish undecide' aria-pressed=false>back to undecided</button>"
        in tam
    )
    r = _post(client, store, action="undecide", speaker="Tamsin", box="???", forms=["Tam"])
    assert r.status_code == 200, r.text
    page = client.get(f"/names?decide={row_id('Tamsin')}").text
    assert "data-card-speaker='Tamsin'" in page and "data-group='card'" in _article(page, "Tamsin")


def test_a_label_made_a_name_again_returns_to_the_card_only_if_undecided(client, store):  # noqa: F811
    assert _post(client, store, action="kind", speaker="Ferryman", kind="role").status_code == 200
    ferry = _article(client.get("/names").text, "Ferryman")
    assert (
        "<span class=kd>label</span><span class=box>-</span><span class=when>from the start</span>"
        in ferry
    )
    assert "data-kind=name>make it a name</button>" in ferry
    _post(client, store, action="kind", speaker="Ferryman", kind="name")
    assert "data-group='decided'" in _article(
        client.get("/names").text, "Ferryman"
    )  # its moment is kept
    _post(client, store, action="kind", speaker="Pell", kind="role")
    assert "data-card-speaker='Pell'" not in client.get("/names").text
    _post(client, store, action="kind", speaker="Pell", kind="name")
    assert "data-card-speaker='Pell'" in client.get("/names").text


def test_no_button_on_the_page_is_disabled_without_its_reason_beside_it(client):  # noqa: F811
    page = client.get("/names").text
    found = list(DISABLED.finditer(page))
    assert found and all(m.group(1) for m in found), [
        m.group(0)[:120] for m in found if not m.group(1)
    ]
    for after in re.findall(r"<input type=checkbox class=exact-case[^>]*disabled>(.{0,22})", page):
        assert after.startswith(" <span class=reason "), after


def test_save_decide_later_is_gone_and_the_table_save_edits_an_undecided_row(client, store):  # noqa: F811
    page = client.get("/names").text
    assert "Save, decide later" not in page and "save-later" not in page
    assert re.search(
        r"class='btn p save-edit' aria-describedby='[^']+-save-why' disabled>Save changes",
        _article(page, "Pell"),
    )
    r = _post(client, store, action="edit", speaker="Pell", box="the clerk", forms=["Pell"])
    assert r.status_code == 200 and "data-card-speaker='Pell'" in client.get("/names").text
