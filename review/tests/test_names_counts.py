"""The counts of names to decide (ADR 0088): the queue link, the card, the header and the rail say the same number,
and a waiting name is in none of them until it returns. Invented names and lines only."""

import re

from fleet_review import names
from test_names import ROWS, write_table
from test_names_app import _post, app_data, client  # noqa: F401  (fixtures)

PELL = {"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"}


def _counts(client) -> dict:  # noqa: F811
    home = client.get("/").text
    page = client.get("/names").text
    head, rail = page.split("<div class=work>")[0], page.split("<aside")[1]
    link = re.search(r"<a class=btn href='/names'>Names(?: &middot; (\d+) to decide)?</a>", home)
    pill = re.search(r"<span class='pill (?:todo|ok)'>(\d+|nothing) to decide</span>", head)
    card = re.search(r"To decide &middot; \d+ of (\d+)</p>", page)
    todo = re.search(r"<span>To decide</span><span class=n>(\d+)</span>", rail)
    return {
        "link": int(link.group(1) or 0),
        "pill": 0 if pill.group(1) == "nothing" else int(pill.group(1)),
        "card": int(card.group(1)) if card else 0,
        "rail": int(todo.group(1)) if todo else 0,
    }


def test_every_count_of_names_to_decide_agrees(client):  # noqa: F811
    assert _counts(client) == {"link": 1, "pill": 1, "card": 1, "rail": 1}


def test_a_waiting_name_leaves_every_count(client, store):  # noqa: F811
    assert _post(client, store, action="wait", speaker="Pell").status_code == 200
    assert _counts(client) == {"link": 0, "pill": 0, "card": 0, "rail": 0}


def test_a_returned_name_counts_again_and_keeps_its_wait_until_decided(app_data, client, store):  # noqa: F811
    # Review Focus 4
    _post(client, store, action="wait", speaker="Pell")
    again = {"scene": "e01_008_001", "order": 6, "text": "Pell, the oars.", "speakerName": "Tamsin"}
    write_table(app_data, ROWS + [PELL, again])
    assert _counts(client) == {"link": 1, "pill": 1, "card": 1, "rail": 1}
    row = next(r for r in names.current(store)[0]["speakers"] if r["speaker"] == "Pell")
    assert row["waiting"] == {"said": 1}
