"""One request computes the names model once (the front page computed it three times and read the script table each
time), a later request computes it afresh, and a save's reply builds no queue. Invented names and lines."""

import pytest
from fleet_review import names
from test_names import ROWS, write_table
from test_names_app import _client, app_data

__all__ = ["app_data"]  # the fixture: a names record, its views and a script table
BROKEN = "script-table.jsonl line 1 is not JSON"  # the queue's note


@pytest.fixture
def reads(monkeypatch):
    """One entry per read of the script table, the costly part of the names model."""
    seen = []
    real = names.game_rows

    def counted(table):
        seen.append(table)
        return real(table)

    monkeypatch.setattr(names, "game_rows", counted)
    return seen


@pytest.mark.parametrize("url", ["/", "/?view=all"])
def test_a_page_reads_the_table_once(app_data, store, reads, url):
    client = _client(app_data, store)
    reads.clear()
    assert client.get(url).status_code == 200
    assert len(reads) == 1


def test_the_next_request_reads_the_table_again(app_data, store):
    client = _client(app_data, store)
    assert BROKEN not in client.get("/?view=all").text
    (app_data / "table" / "script-table.jsonl").write_text("not json\n", "utf-8")
    assert BROKEN in client.get("/?view=all").text  # another process wrote it: no kept copy
    write_table(app_data, ROWS)
    assert BROKEN not in client.get("/?view=all").text


def test_an_unreadable_table_is_a_note_and_is_read_once(app_data, store, reads):
    client = _client(app_data, store)
    (app_data / "table" / "script-table.jsonl").write_text("not json\n", "utf-8")
    reads.clear()
    page = client.get("/?view=all")
    assert page.status_code == 200 and BROKEN in page.text
    assert len(reads) == 1


def test_a_borders_save_answers_without_building_the_queue(app_data, store, reads):
    client = _client(app_data, store)
    reads.clear()
    r = client.post("/api/scene/ch1-s001/borders", json={"action": "confirm"})
    assert r.status_code == 200 and list(r.json()) == ["recorded"]
    assert reads == []
