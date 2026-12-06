"""The names page's endpoint (ADR 0070). Invented names and lines."""

import json

import pytest
from conftest import BASE, PORT, TOKEN
from fastapi.testclient import TestClient
from fleet_review import names
from fleet_review.app import create_app
from fleet_review.media import Media
from fleet_review.sources import canonical_sha
from test_names import LINES, ROWS, TODAY, write_table


@pytest.fixture
def app_data(data, store):
    (data / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": LINES}), "utf-8"
    )
    (data / "ch1" / "names.json").write_text(json.dumps(TODAY), "utf-8")
    write_table(data, ROWS)
    names.migrate_chapter(data, store, "ch1", data / "table")
    # then a new export adds Pell, who talks in ch1 and has no row yet (Review Focus 4)
    write_table(
        data,
        ROWS
        + [{"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"}],
    )
    return data


def _client(data, store, table=True):
    app = create_app(data, TOKEN, PORT, store=store, media=Media(data, run=lambda argv: None),
                     table=data / "table" if table else None)  # fmt: skip
    c = TestClient(app, base_url=BASE, raise_server_exceptions=False)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    return c


@pytest.fixture
def client(app_data, store):
    return _client(app_data, store)


def _sha(store):
    return canonical_sha(names.current(store)[0])


def _post(client, store, **body):
    return client.post("/api/names", json={"based_on": _sha(store), **body})


def test_a_decision_is_one_log_row_and_rewrites_the_record_and_the_view(client, app_data, store):
    # Pell talks in ch1 and has no row: ch1's view is withheld until Pell is decided
    assert _post(client, store, action="rewrite").status_code == 200
    assert not (app_data / "ch1" / "names.json").exists()
    r = _post(client, store, action="decide", speaker="Pell", known_from={"event": "e01_008_001", "order": 5},
              pick={"kind": "first", "index": 0, "event": "e01_008_001", "order": 5, "approximate": False},
              box="the clerk", forms=["Pell"])  # fmt: skip
    assert r.status_code == 200, r.text
    rec, row = names.current(store)
    pell = next(x for x in rec["speakers"] if x["speaker"] == "Pell")
    assert pell == {"speaker": "Pell", "box": "the clerk", "forms": ["Pell"], "kind": "name",
                    "known_from": {"event": "e01_008_001", "order": 5}, "decided_by": "maintainer"}  # fmt: skip
    assert row.value["change"]["action"] == "decide" and r.json()["recorded"] == [row.id]
    assert json.loads(names.record_path(app_data).read_text("utf-8")) == rec
    view = json.loads((app_data / "ch1" / "names.json").read_text("utf-8"))
    assert {"speaker": "Pell", "box": "the clerk", "forms": ["Pell"],
            "shown_from": {"scene": "ch1-s003", "order": 5}} in view["speakers"]  # fmt: skip
    assert r.json()["views"]["ch1"] == "written"


def test_never_in_the_game_is_known_from_null(client, store):
    assert _post(client, store, action="decide", speaker="Pell", known_from=None).status_code == 200
    rec, _ = names.current(store)
    assert next(x for x in rec["speakers"] if x["speaker"] == "Pell")["known_from"] is None


def test_undo_reverts_the_row_and_withdraws_the_view_again(client, app_data, store):
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    assert (app_data / "ch1" / "names.json").exists()
    _, row = names.current(store)
    assert client.post(f"/api/correction/{row.id}/revert").status_code == 200
    assert not (app_data / "ch1" / "names.json").exists()  # Pell is undecided again: no stale view
    assert "Pell" not in names.record_path(app_data).read_text("utf-8")


def test_undo_of_a_change_to_a_confirmed_name_restores_the_record_and_the_view(
    client, app_data, store
):
    assert _post(client, store, action="decide", speaker="Pell", known_from=None).status_code == 200
    before = (app_data / "ch1" / "names.json").read_text("utf-8")
    rec_before = names.record_path(app_data).read_text("utf-8")
    r = _post(
        client, store, action="decide", speaker="Wren", known_from=None, box="the ferryman's mate"
    )
    assert r.status_code == 200
    assert (app_data / "ch1" / "names.json").read_text("utf-8") != before
    _, row = names.current(store)
    assert client.post(f"/api/correction/{row.id}/revert").status_code == 200
    assert (app_data / "ch1" / "names.json").read_text("utf-8") == before
    assert names.record_path(app_data).read_text("utf-8") == rec_before


def test_the_migration_cannot_be_undone_from_the_page(client, store):
    _, row = names.current(store)
    assert client.post(f"/api/correction/{row.id}/revert").status_code == 400


def test_a_change_from_a_stale_tab_is_refused(client, store):
    old = _sha(store)
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    r = client.post(
        "/api/names",
        json={"based_on": old, "action": "decide", "speaker": "Wren", "known_from": None},
    )
    assert r.status_code == 409 and "reload" in r.text


def test_re_deciding_a_migrated_row_checks_based_on_like_any_change(client, store):
    old = _sha(store)  # the record as the migration wrote it
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    before = names.current(store)[1].id
    r = client.post("/api/names", json={"based_on": old, "action": "decide", "speaker": "Tamsin",
                                        "known_from": None})  # fmt: skip
    assert r.status_code == 409 and "reload" in r.text
    assert names.current(store)[1].id == before
    # with the current sha the same re-decide is accepted and the row stops being "migrated"
    assert (
        _post(client, store, action="decide", speaker="Tamsin", known_from=None).status_code == 200
    )
    tam = next(x for x in names.current(store)[0]["speakers"] if x["speaker"] == "Tamsin")
    assert tam["decided_by"] == "maintainer" and tam["known_from"] is None


@pytest.mark.parametrize("body, code, msg", [
    ({"action": "decide", "speaker": "Nobody", "known_from": None}, 404, "Nobody"),
    ({"action": "decide", "speaker": "Pell", "known_from": {"event": "e01_999", "order": 1}}, 400, "not a line"),
    ({"action": "decide", "speaker": "Pell", "known_from": None, "forms": ["", "x"]}, 400, "forms"),
    ({"action": "edit", "speaker": "Pell", "box": "x", "forms": []}, 400, "undecided"),
    ({"action": "kind", "speaker": "Pell", "kind": "hero"}, 400, "kind"),
    ({"action": "fly"}, 400, "action"),
    ({"action": "decide", "speaker": "Pell"}, 400, "known_from"),
    ({"action": "decide", "speaker": ["Pell"], "known_from": None}, 400, "speaker"),
    ({"action": "decide", "speaker": "Pell", "known_from": "unset"}, 400, "not a line"),
    ({"action": "decide", "speaker": "Pell", "known_from": {"event": "e01_008_001", "order": True}}, 400, "not a line"),
    ({"action": "decide", "speaker": "Pell", "known_from": None, "box": 5}, 400, "box"),
    ({"action": "decide", "speaker": "Pell", "known_from": None, "forms": "Pell"}, 400, "forms"),
    ({"action": "decide", "speaker": "Pell", "known_from": None, "box": "x" * 5000}, 400, "box"),
    ({"action": "decide", "speaker": "Pell", "known_from": None, "forms": ["y" * 5000]}, 400, "forms"),
    ({"action": "decide", "speaker": "Pell", "known_from": None, "forms": ["a"] * 1 + [str(i) for i in range(500)]}, 400, "forms"),
    ({"action": "decide", "speaker": "Pell", "known_from": None, "pick": {"kind": "first"}}, 400, "pick"),
    ({"action": "shared", "form": "x" * 5000, "on": True}, 400, "form"),
    ({"action": "shared", "form": "Pell", "on": "yes"}, 400, "shared"),
    ({"action": "edit", "speaker": "Wren", "box": "x"}, 400, "forms"),
])  # fmt: skip
def test_bad_changes_are_refused_and_nothing_is_logged(client, app_data, store, body, code, msg):
    before = names.current(store)[1].id
    rec_file = names.record_path(app_data).read_text("utf-8")
    r = _post(client, store, **body)
    assert r.status_code == code and msg in r.text
    assert names.current(store)[1].id == before
    assert names.record_path(app_data).read_text("utf-8") == rec_file


def test_the_protagonists_forms_are_fixed(client, store):
    rec, _ = names.current(store)
    joker = {"speaker": "Joker", "box": "<HERO_NAME>", "forms": ["<HERO_NAME>"], "kind": "name",
             "known_from": "unset", "decided_by": "migrated"}  # fmt: skip
    store.add(names.SCOPE, names.TARGET, "set", {"record": {**rec, "speakers": rec["speakers"] + [joker]},
              "change": {"action": "test"}})  # fmt: skip
    r = _post(client, store, action="decide", speaker="Joker", known_from=None, forms=["Joe"])
    assert r.status_code == 400 and "forms are fixed" in r.text


def test_forms_are_trimmed_and_deduplicated(client, store):
    r = _post(
        client,
        store,
        action="decide",
        speaker="Pell",
        known_from=None,
        forms=[" Pell ", "pell", "P"],
    )
    assert r.status_code == 200
    pell = next(x for x in names.current(store)[0]["speakers"] if x["speaker"] == "Pell")
    assert pell["forms"] == ["Pell", "P"]


def test_edit_saves_a_decided_row_and_kind_keeps_known_from(client, store):
    _post(client, store, action="decide", speaker="Wren", known_from=None)
    assert (
        _post(
            client, store, action="edit", speaker="Wren", box="the stranger", forms=["W"]
        ).status_code
        == 200
    )
    r = _post(client, store, action="kind", speaker="Wren", kind="role")
    assert r.status_code == 200
    wren = next(x for x in names.current(store)[0]["speakers"] if x["speaker"] == "Wren")
    assert wren["kind"] == "role" and wren["known_from"] is None and wren["forms"] == ["W"]
    assert wren["decided_by"] == "maintainer"


def test_shared_on_purpose_is_stored_and_can_be_taken_back(client, store):
    assert _post(client, store, action="shared", form="Halloway", on=True).status_code == 200
    assert names.current(store)[0]["shared_forms"] == ["Halloway"]
    assert _post(client, store, action="shared", form="halloway", on=False).status_code == 200
    assert names.current(store)[0]["shared_forms"] == []


def test_without_a_record_or_a_table_changes_are_refused(store, app_data):
    from fleet_review.store import Store

    tableless = _client(app_data, store, table=False)
    assert _post(tableless, store, action="rewrite").status_code == 400
    empty = _client(app_data, Store(app_data / "review" / "other.db"))  # a log with no names rows
    r = empty.post("/api/names", json={"based_on": "", "action": "rewrite"})
    assert r.status_code == 409 and "names-migrate" in r.text


def test_a_failed_log_write_leaves_the_record_file_as_the_log_says(
    client, app_data, store, monkeypatch
):
    rec_file = names.record_path(app_data).read_text("utf-8")
    real = store.add

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(store, "add", boom)
    before = names.current(store)[1].id
    r = _post(client, store, action="decide", speaker="Pell", known_from=None)
    assert r.status_code == 500
    monkeypatch.setattr(store, "add", real)
    assert names.current(store)[1].id == before
    assert (
        names.record_path(app_data).read_text("utf-8") == rec_file
    )  # the mirror agrees with the log
    assert _post(client, store, action="decide", speaker="Pell", known_from=None).status_code == 200


def test_a_failed_view_write_keeps_the_row_and_a_rewrite_completes_it(
    client, app_data, store, monkeypatch
):
    real = names.write_views

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(names, "write_views", boom)
    r = _post(client, store, action="decide", speaker="Pell", known_from=None)
    assert r.status_code == 500
    rec, row = names.current(store)  # the log has the decision: it is the truth
    assert row.value["change"]["action"] == "decide"
    assert json.loads(names.record_path(app_data).read_text("utf-8")) == rec
    monkeypatch.setattr(names, "write_views", real)
    assert _post(client, store, action="rewrite").status_code == 200
    assert (app_data / "ch1" / "names.json").exists()


def test_a_failed_mirror_during_undo_can_be_completed_with_a_rewrite(
    client, app_data, store, monkeypatch
):
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    _, row = names.current(store)
    real = names.write_views
    monkeypatch.setattr(names, "write_views", lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
    assert client.post(f"/api/correction/{row.id}/revert").status_code == 500
    monkeypatch.setattr(names, "write_views", real)
    assert _post(client, store, action="rewrite").status_code == 200
    assert not (app_data / "ch1" / "names.json").exists()
    assert "Pell" not in names.record_path(app_data).read_text("utf-8")
