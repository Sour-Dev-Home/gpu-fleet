"""The names page's endpoint (ADR 0070). Invented names and lines."""

import json
import re

import pytest
from conftest import BASE, PORT, TOKEN
from fastapi.testclient import TestClient
from fleet_review import names
from fleet_review.app import create_app
from fleet_review.media import Media
from fleet_review.sources import canonical_sha, load_scenes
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
    # the views as the log and this table give them: ch1's is withheld while Pell is undecided (a leftover file
    # would be "out of date", review I2, which the tests below check on purpose)
    names.mirror(data, store, data / "table", load_scenes(data))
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
    ({"action": "edit", "speaker": "Pell", "box": "x", "forms": [], "exact_case": 1}, 400, "exact_case"),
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
    assert _post(client, store, action="shared", form="Tam", on=True).status_code == 200
    assert names.current(store)[0]["shared_forms"] == ["Tam"]
    assert _post(client, store, action="shared", form="tam", on=False).status_code == 200
    assert names.current(store)[0]["shared_forms"] == []
    r = _post(client, store, action="shared", form="Halloway", on=True)  # no speaker has it
    assert r.status_code == 400 and "no speaker has that form" in r.text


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
    real = names.put_views

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(names, "put_views", boom)
    r = _post(client, store, action="decide", speaker="Pell", known_from=None)
    assert r.status_code == 500
    rec, row = names.current(store)  # the log has the decision: it is the truth
    assert row.value["change"]["action"] == "decide"
    assert json.loads(names.record_path(app_data).read_text("utf-8")) == rec
    monkeypatch.setattr(names, "put_views", real)
    assert _post(client, store, action="rewrite").status_code == 200
    assert (app_data / "ch1" / "names.json").exists()


def test_a_failed_mirror_during_undo_can_be_completed_with_a_rewrite(
    client, app_data, store, monkeypatch
):
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    _, row = names.current(store)
    real = names.listen.write_json_atomic
    record_file = names.record_path(app_data)

    def boom(path, doc):  # the record file's write inside Undo's mirror fails
        if path == record_file:
            raise OSError("disk full")
        return real(path, doc)

    monkeypatch.setattr(names.listen, "write_json_atomic", boom)
    r = client.post(f"/api/correction/{row.id}/revert")
    assert r.status_code == 500 and "press Rewrite" in r.json()["detail"]
    monkeypatch.setattr(names.listen, "write_json_atomic", real)
    assert "Pell" in record_file.read_text("utf-8")  # the file is stale: the log has the Undo
    assert _post(client, store, action="rewrite").status_code == 200
    assert not (app_data / "ch1" / "names.json").exists()
    assert "Pell" not in record_file.read_text("utf-8")  # rewrite heals the record file too


def test_a_failed_record_write_during_undo_leaves_no_stale_view(
    client, app_data, store, monkeypatch
):
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    view = app_data / "ch1" / "names.json"
    undone_state = view.read_bytes()  # the view that names Pell: the row being undone
    _, row = names.current(store)
    real = names.listen.write_json_atomic

    def boom(path, doc):
        if path == names.record_path(app_data):
            raise OSError("disk full")
        return real(path, doc)

    monkeypatch.setattr(names.listen, "write_json_atomic", boom)
    assert client.post(f"/api/correction/{row.id}/revert").status_code == 500
    assert not view.exists() or view.read_bytes() != undone_state


def _add_joker(store):
    rec, _ = names.current(store)
    joker = {"speaker": "Joker", "box": "<HERO_NAME>", "forms": ["<HERO_NAME>"], "kind": "name",
             "known_from": "unset", "decided_by": "migrated"}  # fmt: skip
    store.add(names.SCOPE, names.TARGET, "set", {"record": {**rec, "speakers": rec["speakers"] + [joker]},
              "change": {"action": "test"}})  # fmt: skip


def test_undoing_an_older_row_is_refused_and_the_next_undo_keeps_the_earlier_decision(
    client, app_data, store
):
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    _, a = names.current(store)
    _post(client, store, action="decide", speaker="Wren", known_from=None)
    _, b = names.current(store)
    r = client.post(f"/api/correction/{a.id}/revert")
    assert r.status_code == 409 and "reload" in r.text
    assert names.current(store)[1].id == b.id and len(store.history(names.SCOPE)) == 3
    assert client.post(f"/api/correction/{b.id}/revert").status_code == 200
    pell = next(x for x in names.current(store)[0]["speakers"] if x["speaker"] == "Pell")
    assert pell["known_from"] is None and pell["decided_by"] == "maintainer"  # still decided


def test_undo_waits_for_a_change_in_progress(client, app_data, store):
    import threading
    import time

    from fleet_review import app as app_mod

    _post(client, store, action="decide", speaker="Pell", known_from=None)
    _, row = names.current(store)
    n = len(store.history(names.SCOPE))
    done = []
    with app_mod.NAMES_LOCK:  # a names change holds the lock
        t = threading.Thread(
            target=lambda: done.append(client.post(f"/api/correction/{row.id}/revert"))
        )
        t.start()
        time.sleep(0.4)
        assert len(store.history(names.SCOPE)) == n  # Undo has not logged its row yet
    t.join(10)
    assert done[0].status_code == 200 and len(store.history(names.SCOPE)) == n + 1


def test_the_protagonist_cannot_change_forms_via_the_box_or_become_a_role(client, store):
    _add_joker(store)
    before = names.current(store)[1].id
    r = _post(
        client, store, action="decide", speaker="Joker", known_from=None, box="x", forms=["Joe"]
    )
    assert r.status_code == 400 and "fixed" in r.text
    r = _post(client, store, action="decide", speaker="Joker", known_from=None, box="x")
    assert r.status_code == 400 and "fixed" in r.text
    r = _post(client, store, action="kind", speaker="Joker", kind="role")
    assert r.status_code == 400 and "protagonist is a name" in r.text
    assert names.current(store)[1].id == before
    # unchanged box and forms are fine
    r = _post(client, store, action="decide", speaker="Joker", known_from=None,
              box="<HERO_NAME>", forms=["<HERO_NAME>"])  # fmt: skip
    assert r.status_code == 200


def test_undo_without_a_table_is_refused_and_logs_nothing(app_data, store, client):
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    _, row = names.current(store)
    n = len(store.history(names.SCOPE))
    tableless = _client(app_data, store, table=False)
    r = tableless.post(f"/api/correction/{row.id}/revert")
    # 400, not 409: the page says why instead of "changed in another tab"
    assert r.status_code == 400 and "script table" in r.text
    assert len(store.history(names.SCOPE)) == n and names.current(store)[1].id == row.id


def _decide_pell_then_wren(client, store, app_data):
    assert _post(client, store, action="decide", speaker="Pell", known_from=None).status_code == 200
    r = _post(
        client, store, action="decide", speaker="Wren", known_from=None, box="the ferryman's mate"
    )
    assert r.status_code == 200
    return names.current(store)[1], (app_data / "ch1" / "names.json").read_bytes()


def test_undo_with_the_table_file_gone_is_refused_and_leaves_log_and_view_as_they_are(
    client, app_data, store
):
    # review I1 probe 1: it used to log the revert, answer 200 and leave ch1's view naming the undone Wren change
    row, view = _decide_pell_then_wren(client, store, app_data)
    n = len(store.history(names.SCOPE))
    (app_data / "table" / "script-table.jsonl").unlink()
    r = client.post(f"/api/correction/{row.id}/revert")
    assert r.status_code == 400 and "script table" in r.text
    assert len(store.history(names.SCOPE)) == n and names.current(store)[1].id == row.id
    assert (app_data / "ch1" / "names.json").read_bytes() == view  # still what the log says
    # re-review N2: the server was started with --table; the file is what is missing, named from the data folder
    detail = r.json()["detail"]
    assert (
        "table/script-table.jsonl" in detail
        and "--table" not in detail
        and "nothing saved" in detail
    )
    r = _post(client, store, action="decide", speaker="Pell", known_from=None)
    assert r.status_code == 400 and "table/script-table.jsonl" in r.json()["detail"]
    assert "--table" not in r.json()["detail"]


def test_a_table_speaker_with_no_record_row_is_guarded_in_a_chapter_where_they_do_not_talk(
    client, app_data, store
):
    # re-review N1 (ADR 0085): Corvin has no record row and talks only in ch2, yet ch1's view must guard him
    write_table(app_data, ROWS + [
        {"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"},
        {"scene": "e02_001", "order": 3, "text": "Over here.", "speakerName": "Corvin"},
    ])  # fmt: skip
    assert _post(client, store, action="decide", speaker="Pell", known_from=None).status_code == 200
    assert "Corvin" not in json.dumps(names.current(store)[0])  # still no record row: undecided
    view = json.loads((app_data / "ch1" / "names.json").read_text("utf-8"))
    corvin = next(sp for sp in view["speakers"] if sp["speaker"] == "Corvin")
    assert corvin["shown_from"] is None
    from fleet_review import pass2rules

    assert "Corvin" in pass2rules.guarded_names(
        ["Tamsin", "Wren", "Ferryman", "Pell"], view["speakers"]
    )
    # the page computes the same view, so the file is not reported out of date
    assert "out of date" not in client.get("/names").text


def test_undo_with_an_unreadable_table_is_refused_and_logs_nothing(client, app_data, store):
    # review I1 probe 2: it used to log the revert, then fail with every view left as the undone change had it
    row, view = _decide_pell_then_wren(client, store, app_data)
    n = len(store.history(names.SCOPE))
    with (app_data / "table" / "script-table.jsonl").open("a", encoding="utf-8") as f:
        f.write("{not json\n")
    r = client.post(f"/api/correction/{row.id}/revert")
    assert r.status_code == 400 and "nothing saved" in r.text and "not JSON" in r.text
    assert len(store.history(names.SCOPE)) == n and names.current(store)[1].id == row.id
    assert (app_data / "ch1" / "names.json").read_bytes() == view


def test_a_save_with_a_captured_chapter_the_table_has_no_rows_for_is_refused_and_logs_nothing(
    client, app_data, store
):
    # review I1 probe 3: write_views refused after the log row, leaving ch1's view as it was
    assert _post(client, store, action="decide", speaker="Pell", known_from=None).status_code == 200
    view = (app_data / "ch1" / "names.json").read_bytes()
    n = len(store.history(names.SCOPE))
    write_table(
        app_data, [{"scene": "e05_001", "order": 1, "text": "Elsewhere.", "speakerName": "Wren"}]
    )
    r = _post(
        client, store, action="decide", speaker="Wren", known_from=None, box="the ferryman's mate"
    )
    assert r.status_code == 400 and "nothing saved" in r.text and "ch1" in r.text
    assert len(store.history(names.SCOPE)) == n
    assert (app_data / "ch1" / "names.json").read_bytes() == view


def test_a_rewrite_that_cannot_read_the_table_withdraws_every_view_and_says_so(
    client, app_data, store
):
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    assert (app_data / "ch1" / "names.json").exists()
    with (app_data / "table" / "script-table.jsonl").open("a", encoding="utf-8") as f:
        f.write("{not json\n")
    r = _post(client, store, action="rewrite")
    assert r.status_code == 500 and "every chapter view was withdrawn" in r.json()["detail"]
    assert not (app_data / "ch1" / "names.json").exists()


def test_rewrite_heals_a_stale_record_file(client, app_data, store):
    names.record_path(app_data).write_text('{"stale": true}', "utf-8")
    assert _post(client, store, action="rewrite").status_code == 200
    assert json.loads(names.record_path(app_data).read_text("utf-8")) == names.current(store)[0]


def test_a_view_that_cannot_be_rewritten_is_withdrawn_not_left_stale(
    client, app_data, store, monkeypatch
):
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    view = app_data / "ch1" / "names.json"
    assert view.exists()
    real = names.listen.write_json_atomic

    def boom(path, doc):
        if path == view:
            raise OSError("disk full")
        return real(path, doc)

    monkeypatch.setattr(names.listen, "write_json_atomic", boom)
    r = _post(
        client,
        store,
        action="decide",
        speaker="Tamsin",
        known_from={"event": "e01_008_001", "order": 2},
    )
    assert r.status_code == 500
    body = r.json()
    assert (
        "saved" in body["detail"]
        and "Rewrite" in body["detail"]
        and "every chapter view was withdrawn" in body["detail"]
        and body["recorded"] == [names.current(store)[1].id]
    )
    assert not view.exists()  # no stale view that could name someone too early


def test_a_failed_first_record_write_logs_nothing(client, app_data, store, monkeypatch):
    before = names.current(store)[1].id
    rec_file = names.record_path(app_data).read_text("utf-8")

    def boom(path, doc):
        raise OSError("disk full")

    monkeypatch.setattr(names.listen, "write_json_atomic", boom)
    assert _post(client, store, action="decide", speaker="Pell", known_from=None).status_code == 500
    monkeypatch.undo()
    assert names.current(store)[1].id == before
    assert names.record_path(app_data).read_text("utf-8") == rec_file


def test_a_failed_restore_reports_the_original_error(app_data, store, monkeypatch):
    rec, _ = names.current(store)
    calls = []
    real = names.listen.write_json_atomic

    def flaky(path, doc):
        calls.append(path)
        if len(calls) > 1:
            raise OSError("restore failed")
        return real(path, doc)

    def no_add(*a, **k):
        raise RuntimeError("log failed")

    monkeypatch.setattr(names.listen, "write_json_atomic", flaky)
    monkeypatch.setattr(store, "add", no_add)
    with pytest.raises(RuntimeError, match="log failed") as e:
        names.save(app_data, store, {**rec, "shared_forms": ["Tam"]}, {"action": "t"}, producer="t")
    assert isinstance(e.value.__cause__, OSError)


@pytest.mark.parametrize("pick, known_from", [
    ({"kind": "first", "index": -1, "event": "e01_008_001", "order": 5, "approximate": False},
     {"event": "e01_008_001", "order": 5}),
    ({"kind": "first", "index": 0, "event": "nowhere", "order": 99, "approximate": True}, None),
    ({"kind": "first", "index": 0, "event": "e01_008_001", "order": 2, "approximate": False},
     {"event": "e01_008_001", "order": 5}),
])  # fmt: skip
def test_a_pick_must_be_sane_and_match_the_decision(client, store, pick, known_from):
    before = names.current(store)[1].id
    r = _post(client, store, action="decide", speaker="Pell", known_from=known_from, pick=pick)
    assert r.status_code == 400 and "pick" in r.text
    assert names.current(store)[1].id == before


def test_the_page_uses_the_frame_with_one_header_primary_and_undecided_first(client, store):
    page = client.get("/names").text
    head = page.split("<div class=work>")[0]
    assert head.count("btn p") == 1 and "id=next-undecided" in head
    assert "Next undecided" in head and "waits for 1" in head  # ch1 waits for Pell
    order = [page.index(f"data-speaker='{s}'") for s in ("Pell", "Tamsin")]
    assert order[0] < order[1]  # Pell is undecided; Tamsin is migrated (Check)
    assert "id=grp-check" in page and "moved from the hand-written chapter file" in page


def test_an_open_row_offers_the_two_candidate_kinds_with_the_said_one_picked(client):
    page = client.get("/names").text
    pell = page.split("data-speaker='Pell'")[1].split("</article>")[0]
    assert "Their first line" in pell and "class='btn p known'" in pell
    assert "run-time capture from the mod (not filed)" in pell
    import re

    wren = page.split("data-speaker='Wren'")[1].split("</article>")[
        0
    ]  # "Ask Wren about the lamps."
    radios = re.findall(r"<input[^>]*type=radio[^>]*>", wren)
    first_said = next(r for r in radios if "data-kind='said'" in r)
    assert " checked" in first_said and not any(" checked" in r for r in radios if r != first_said)


def test_the_rail_lists_chapter_files_and_offers_undo_after_a_change(client, store):
    page = client.get("/names").text
    assert "id=names-undo" not in page  # only the migration so far
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    page = client.get("/names").text
    _, row = names.current(store)
    assert f"data-id='{row.id}'" in page and "written" in page


def test_without_a_record_the_page_says_how_to_migrate(data, store):
    c = _client(data, store)
    page = c.get("/names").text
    assert c.get("/names").status_code == 200 and "names-migrate" in page and "btn p" not in page


def test_a_record_row_the_table_no_longer_has_is_kept_and_marked(client, store):
    rec, _ = names.current(store)
    oswin = {"speaker": "Oswin", "box": "the monk", "forms": [], "kind": "name", "known_from": None,
             "decided_by": "maintainer"}  # fmt: skip
    store.add(names.SCOPE, names.TARGET, "set", {"record": {**rec, "speakers": rec["speakers"] + [oswin]},
              "change": {"action": "test"}})  # fmt: skip
    row = client.get("/names").text.split("data-speaker='Oswin'")[1].split("</article>")[0]
    assert "not in the table" in row  # renamed by a new export, say: shown, never deleted


def test_a_shared_form_is_red_on_both_rows_until_marked(client, store):
    rec, _ = names.current(store)
    rec["speakers"][0]["forms"] = ["Tam", "Halloway"]
    rec["speakers"][1]["forms"] = ["Halloway"]
    store.add(names.SCOPE, names.TARGET, "set", {"record": rec, "change": {"action": "test"}})
    page = client.get("/names").text
    assert page.count("shared form") >= 2 and "class=bad" in page
    _post(client, store, action="shared", form="Halloway", on=True)
    assert "shared form" not in client.get("/names").text


def _article(page, speaker):
    return page.split(f"data-speaker='{speaker}'")[1].split("</article>")[0]


def test_opening_the_page_changes_nothing(client, app_data, store):
    view = app_data / "ch1" / "names.json"
    view.write_text(json.dumps(TODAY), "utf-8")  # a leftover file the page reports as out of date
    before = (
        view.read_bytes(),
        names.record_path(app_data).read_bytes(),
        len(store.history(names.SCOPE)),
    )
    assert client.get("/names").status_code == 200
    # ch1 waits for Pell, but showing that must not withdraw (or write) any file: only a change does
    after = (
        view.read_bytes(),
        names.record_path(app_data).read_bytes(),
        len(store.history(names.SCOPE)),
    )
    assert after == before


def test_every_value_from_the_record_and_the_table_is_escaped(client, app_data, store):
    rec, _ = names.current(store)
    odd = {"speaker": "O'Dell <b>", "box": "the <i>monk</i>", "forms": ["Del'<s>"], "kind": "name",
           "known_from": "unset", "decided_by": "maintainer"}  # fmt: skip
    store.add(names.SCOPE, names.TARGET, "set", {"record": {**rec, "speakers": rec["speakers"] + [odd]},
              "change": {"action": "test"}})  # fmt: skip
    write_table(app_data, ROWS + [
        {"scene": "e01_008_001", "order": 6, "text": "A <u>context</u> line.", "speakerName": "Tamsin"},
        {"scene": "e01_008_001", "order": 7, "text": "Hello <script>x</script>, O'Dell <b> and <em>after</em>.",
         "speakerName": "O'Dell <b>"}])  # fmt: skip
    page = client.get("/names").text
    for raw in (
        "Dell <b>",
        "dell <b>",
        "<i>monk",
        "Del'<s>",
        "<script>x",
        "<u>context",
        "<em>after",
    ):
        assert raw not in page, raw
    assert "data-speaker='O&#x27;Dell &lt;b&gt;'" in page and "the &lt;i&gt;monk&lt;/i&gt;" in page
    assert "&lt;script&gt;x&lt;/script&gt;" in page  # the line, shown as text in its context


def test_without_a_table_the_page_is_read_only(app_data, store):
    page = _client(app_data, store, table=False).get("/names").text
    assert "read only" in page and "--table" in page and "btn p" not in page


def test_the_header_primary_is_disabled_with_its_reason_when_nothing_is_undecided(client, store):
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    head = client.get("/names").text.split("<div class=work>")[0]
    assert "id=next-undecided disabled" in head and "Every speaker is decided" in head
    assert "every speaker decided" in head  # the status pill


def test_accent_buttons_are_the_header_one_and_one_per_closed_row_detail(client):
    import re

    page = client.get("/names").text
    work = page.split("<div class=work>")[1]
    for art in re.findall(r"<article.*?</article>", work, re.DOTALL):
        assert art.count("btn p") <= 1
        if "btn p" in art:  # only inside the row's detail, which is hidden until the row is opened
            assert art.index("<div class=detail hidden") < art.index("btn p")
    assert "btn p" not in work.split("<aside")[1]  # the rail has none


@pytest.fixture
def ch4(app_data):
    # an uncaptured chapter where Wren is named six times (invented lines)
    extra = [{"scene": "e04_012_001", "order": o, "text": f"Wren, wait {o}.", "speakerName": "Pell"}
             for o in range(30, 36)]  # fmt: skip
    write_table(app_data, ROWS + [{"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.",
                                   "speakerName": "Pell"}] + extra)  # fmt: skip
    return app_data


def test_the_page_computes_the_chapter_views_the_writer_would(ch4, client, store, monkeypatch):
    from fleet_review import app as app_module
    from fleet_review.sources import load_scenes

    # re-review N3: the page passes said= from its word index; the writer scans in full. Orrin talks only in ch4,
    # is decided by the maintainer (so not kept by "migrated"), and is said in ch1 only as "Orrinͅ" (U+0345: not
    # a word character for the guards' matcher, but casefolded to a Greek iota, re-review N1)
    write_table(ch4, ROWS + [
        {"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"},
        {"scene": "e01_008_001", "order": 6, "text": "Orrinͅ went ahead.", "speakerName": "Pell"},
        {"scene": "e04_012_001", "order": 40, "text": "Row on.", "speakerName": "Orrin"}])  # fmt: skip
    for who in ("Pell", "Orrin"):
        assert _post(client, store, action="decide", speaker=who, known_from=None, box=who,
                     forms=[]).status_code == 200  # fmt: skip
    seen = {}
    real = app_module.pages.names_page
    monkeypatch.setattr(app_module.pages, "names_page", lambda m: seen.update(m) or real(m))
    assert client.get("/names").status_code == 200
    record = names.current(store)[0]
    chapters, by, captured, _ = names.inputs(ch4, ch4 / "table", load_scenes(ch4))
    full = {ch: names.chapter_view(record, chapters[ch], by[ch], captured) for ch in by}
    assert "Orrin" in [s["speaker"] for s in full["ch1"].doc["speakers"]]
    assert {ch: v for ch, v in seen["views"].items() if ch in by} == full


def test_a_candidate_shows_its_frame_where_and_context_or_says_not_captured(ch4, client):
    wren = _article(client.get("/names").text, "Wren")
    # the captured one: a frame at the line's start, Play, the where line and the hit marked
    assert "<img loading=lazy src='/media/ch1-s002/frame?t=12.000'" in wren
    assert "class=play data-scene='ch1-s002' data-t='12.000' data-end='14.000'" in wren
    assert "ch1 · e01_007_001 · line 4 · scene ch1-s002" in wren
    assert "Ask <mark>Wren</mark> about the lamps." in wren
    # the uncaptured ones: no frame, approximate, ordered by event id; two lines of context before the hit
    assert "not captured yet" in wren and "approximate" in wren
    assert "ch4 · e04_012_001 · line 30 · order by event id" in wren
    assert "<mark>Wren</mark>, wait 32." in wren and "wait 30." in wren.split("wait 32.")[0]
    assert "2 more" in wren  # 7 said, 5 shown


def test_the_candidates_are_in_game_order_and_a_shared_moment_is_shown_once(ch4, client):
    pell = _article(client.get("/names").text, "Pell")
    # Pell's first line is also where the name is said: one candidate, picked
    assert pell.count("type=radio") == 1 and "Their first line" in pell and " checked" in pell
    wren = _article(client.get("/names").text, "Wren")
    first, said = wren.index("data-kind='first'"), wren.index("data-kind='said' data-index='0'")
    assert said < first  # ch1 e01_007 (said) before ch1 e01_008 (Wren's first line)


def test_a_proposed_role_row_offers_confirm_and_keep_a_name(client):
    ferry = _article(client.get("/names").text, "Ferryman")
    assert "data-group='role?'" in ferry and "class='pill todo'>role?" in ferry
    assert "class='btn confirm-role'" in ferry and "class='btn keep-name'" in ferry
    # as in the mockup, Confirm role is also on the closed row's line, so a list of roles is quick to confirm
    assert "class='btn confirm-role quick'" in ferry.split("<div class=detail")[0]


def test_the_chapter_list_offers_talks_in_and_revealed_in(client, store):
    _post(
        client,
        store,
        action="decide",
        speaker="Pell",
        known_from={"event": "e01_008_001", "order": 5},
    )
    page = client.get("/names").text
    assert "<option value='ch1'>Talks in ch1</option>" in page
    assert "<option value='reveal:ch1'>Revealed in ch1</option>" in page
    assert "data-reveal='ch1'" in _article(page, "Pell") and "data-reveal=''" in _article(
        page, "Wren"
    )


def test_the_protagonist_row_has_fixed_forms_and_shows_the_stand_in(client, store):
    _add_joker(store)
    joker = _article(client.get("/names").text, "Joker")
    assert "the protagonist&#x27;s forms are fixed: &lt;HERO_NAME&gt;" in joker
    assert "class=forms" in joker and "readonly" in joker.split("class=forms")[1].split(">")[0]
    assert ">protagonist<" in joker and "<span class=nm>the protagonist" in joker


def _exact_box(article):
    return re.search(r"<input[^>]*class=exact-case[^>]*>", article).group(0)


def test_the_exact_case_box_is_shown_and_its_save_is_stored_and_written_to_the_view(
    client, app_data, store
):
    # ADR 0086: a name that is also an ordinary word counts only in its exact spelling
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    _post(client, store, action="decide", speaker="Wren", known_from=None)
    wren = _article(client.get("/names").text, "Wren")
    assert "Also an ordinary word: count only this exact spelling" in wren
    assert "checked" not in _exact_box(wren)
    r = _post(
        client, store, action="edit", speaker="Wren", box="the stranger", forms=[], exact_case=True
    )
    assert r.status_code == 200, r.text
    row = next(x for x in names.current(store)[0]["speakers"] if x["speaker"] == "Wren")
    assert row["exact_case"] is True
    assert "checked" in _exact_box(_article(client.get("/names").text, "Wren"))
    view = json.loads((app_data / "ch1" / "names.json").read_text("utf-8"))
    assert next(sp for sp in view["speakers"] if sp["speaker"] == "Wren")["exact_case"] is True
    _post(
        client, store, action="edit", speaker="Wren", box="the stranger", forms=[], exact_case=False
    )
    row = next(x for x in names.current(store)[0]["speakers"] if x["speaker"] == "Wren")
    assert "exact_case" not in row
    assert (
        _post(
            client, store, action="edit", speaker="Wren", box="x", forms=[], exact_case=1
        ).status_code
        == 400
    )


def test_the_protagonists_exact_case_box_is_disabled(client, store):
    _add_joker(store)
    joker = _article(client.get("/names").text, "Joker")
    assert "disabled" in _exact_box(joker)


def test_a_decided_row_offers_save_and_move_the_moment(client, store):
    _post(client, store, action="decide", speaker="Tamsin", known_from=None)
    tam = _article(client.get("/names").text, "Tamsin")
    assert "data-group='decided'" in tam and "btn p" not in tam
    assert "<button type=button class='btn save-edit' disabled>Saved</button>" in tam
    assert "class='btn known'" in tam and "Move the moment here" in tam
    assert "never in the game" in tam  # the reveal column


def test_the_decision_names_the_chapter_files_it_rewrites(client):
    pell = _article(client.get("/names").text, "Pell")
    assert "Rewrites the names.json of: ch1" in pell


@pytest.mark.parametrize("body, said", [
    ({"action": "decide", "speaker": "Pell", "known_from": None}, "Pell: never in the game"),
    ({"action": "decide", "speaker": "Pell", "known_from": {"event": "e01_008_001", "order": 5}},
     "Pell: known from ch1 · ch1-s003 · 5"),
    ({"action": "kind", "speaker": "Ferryman", "kind": "role"}, "Ferryman: role"),
    ({"action": "shared", "form": "Tam", "on": True}, "Tam: shared on purpose"),
    ({"action": "edit", "speaker": "Wren", "box": "the stranger", "forms": ["W"]}, "Wren: edit"),
])  # fmt: skip
def test_the_last_change_is_summarised_in_one_line_with_undo(client, store, body, said):
    assert _post(client, store, **body).status_code == 200
    rail = client.get("/names").text.split("<aside")[1]
    assert said in rail and "id=names-undo" in rail


def test_the_rail_to_do_links_undecided_talk_per_chapter_and_the_chapter_file_waits(client):
    rail = client.get("/names").text.split("<aside")[1]
    assert (
        "href='/names?filter=undecided&amp;chapter=ch1'><span>Undecided, talk in ch1</span>" in rail
    )
    assert "<span class='pill todo'>waits for 1</span>" in rail
    assert "Roles to confirm" in rail and "href='#grp-check'" in rail
    assert (
        "<summary>How this page works</summary>" in rail and "<summary>Settings</summary>" in rail
    )
    assert "id=per-kind" in rail and "id=hide-uncaptured" in rail


def test_the_page_loads_its_scripts_and_the_list_carries_based_on(client, store):
    page = client.get("/names").text
    for s in ("bible-plan.js", "names-plan.js", "names.js"):
        assert f"/static/{s}?v=" in page
    assert f"id=names-list data-based-on='{_sha(store)}'" in page
    assert "<dialog id=lightbox" in page and "preload=none" in page


# GET /names on a game-sized table (the real one has 29,752 lines), timed around the request alone: 50 s before the
# word index (Task 6 review I2), about 0.27 s after on the maintainer's PC. The matcher-call count is the real guard
# (re-review N5); 10 s is a backstop that only a disaster crosses, so a slow shared CI runner never flakes it
PAGE_BOUND_S = 10.0


def test_the_protagonist_is_never_shown_by_the_default_name(app_data, client, store):
    import re

    # review M1: the header's reason, the candidates' context and the Last change say "the protagonist"
    _add_joker(store)
    write_table(app_data, ROWS + [
        {"scene": "e01_007_001", "order": 3, "text": "Lamps again.", "speakerName": "Joker"},
        {"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"}])  # fmt: skip

    def visible():  # the page's text only, without tags or their attributes
        return re.sub(r"<[^>]*>", "", client.get("/names").text)

    text = visible()
    assert "Joker" not in text
    assert "waits for 2 of them: the protagonist, Pell" in text  # the view's order: by speaker id
    assert (
        "the protagonist:</span> &ldquo;Lamps again.&rdquo;" in client.get("/names").text
    )  # Wren's context
    rec = names.current(store)[0]
    joker = next(r for r in rec["speakers"] if r["speaker"] == "Joker")
    assert _post(client, store, action="decide", speaker="Joker", known_from=None, box=joker["box"],
                 forms=joker["forms"]).status_code == 200  # fmt: skip
    text = visible()
    assert "Joker" not in text and "the protagonist: never in the game" in text
    # re-review N2: a form Wren shares with the protagonist names the protagonist by the display name too
    wren = next(r for r in names.current(store)[0]["speakers"] if r["speaker"] == "Wren")
    assert _post(client, store, action="decide", speaker="Wren", known_from=wren["known_from"], box=wren["box"],
                 forms=["<HERO_NAME>"]).status_code == 200  # fmt: skip
    text = visible()
    assert "Joker" not in text and "is also a form of the protagonist." in text


def test_keeping_a_migrated_from_line_one_moment_confirms_the_row_as_it_is(client, store):
    # review I3: migration maps "named from line 1" to order 0, which no table line has
    order0 = {"event": "e01_006_001", "order": 0}
    ferry = next(r for r in names.current(store)[0]["speakers"] if r["speaker"] == "Ferryman")
    assert ferry["known_from"] == order0 and ferry["decided_by"] == "migrated"
    r = _post(
        client, store, action="decide", speaker="Ferryman", known_from=order0
    )  # what keep-moment posts
    assert r.status_code == 200, r.text
    ferry = next(r for r in names.current(store)[0]["speakers"] if r["speaker"] == "Ferryman")
    assert ferry["known_from"] == order0 and ferry["decided_by"] == "maintainer"
    # a moment that is not the row's own still has to be a table line (Task 5's rule for new moments)
    r = _post(client, store, action="decide", speaker="Pell", known_from=order0)
    assert r.status_code == 400 and "not a line" in r.text


def test_undecided_counts_the_same_everywhere_including_a_proposed_role(app_data, client):
    import re

    # Bram is new in the table, box = speaker and nobody says his name: proposed as a role, and still undecided
    write_table(app_data, ROWS + [
        {"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"},
        {"scene": "e01_008_001", "order": 6, "text": "Mind the rope.", "speakerName": "Bram"}])  # fmt: skip
    page = client.get("/names").text
    head, rail = page.split("<div class=work>")[0], page.split("<aside")[1]
    bram = _article(page, "Bram")
    assert "data-group='role?'" in bram and "data-unset=1" in bram
    pill = int(re.search(r"<span class='pill todo'>(\d+) undecided</span>", head).group(1))
    why = int(re.search(r"waits for (\d+) of them", head).group(1))
    todo = int(re.search(r"<span>Undecided</span><span class=n>(\d+)</span>", rail).group(1))
    talk = int(
        re.search(r"<span>Undecided, talk in ch1</span><span class=n>(\d+)</span>", rail).group(1)
    )
    file = int(re.search(r"<span class='pill todo'>waits for (\d+)</span>", rail).group(1))
    # what ?filter=undecided&chapter=ch1 shows: NamesPlan.filterRows keeps data-unset=1 rows talking in ch1
    listed = sum(
        "data-unset=1" in a and "ch1" in re.search(r"data-chapters='([^']*)'", a).group(1).split()
        for a in re.findall(r"<article.*?</article>", page, re.DOTALL)
    )
    assert pill == why == todo == talk == file == listed == 2  # Pell and Bram


def test_the_page_renders_a_game_sized_table_within_its_bound(data, store, monkeypatch):
    import time

    from fleet_review import pass2rules

    # synthetic, invented: 300 speakers and 30,000 lines; ch1 (captured) holds 3,000 of them. Every 10th line says
    # someone's name, so each speaker has said candidates in many chapters.
    speakers = [f"Spk{i:03d}" for i in range(300)]
    ch1 = ("e01_006_001", "e01_007_001", "e01_008_001")
    rows = []
    for n in range(30000):
        ev = ch1[n % 3] if n < 3000 else f"e{2 + n % 9:02d}_{n % 50:03d}"
        named = f" Ask {speakers[(n * 7) % 300]}." if n % 10 == 0 else ""
        rows.append({"scene": ev, "order": n, "text": f"Line {n} about the lamps.{named}",
                     "speakerName": speakers[n % 300]})  # fmt: skip
    write_table(data, rows)
    rec = [{"speaker": s, "box": f"the {s.lower()}", "forms": [f"{s}x"], "kind": "name",
            "known_from": ["unset", None, {"event": rows[i].get("scene"), "order": i}][i % 3],
            "decided_by": "maintainer"} for i, s in enumerate(speakers)]  # fmt: skip
    store.add(names.SCOPE, names.TARGET, "set", {"record": {"speakers": rec, "shared_forms": []},
              "change": {"action": "migrate", "chapter": "ch1"}})  # fmt: skip
    c = _client(data, store)
    calls = [0]
    real = pass2rules._names_in

    def counted(text, own, exact=()):
        calls[0] += 1
        return real(text, own, exact)

    monkeypatch.setattr(pass2rules, "_names_in", counted)
    t0 = time.perf_counter()
    r = c.get("/names")
    took = time.perf_counter() - t0
    assert r.status_code == 200 and r.text.count("<article") == 300
    # the main check, independent of the machine: a full scan per speaker makes about 3 x 300 x 30,000 matcher calls
    # (27 million), the index without chapter_view(said=) about 900,000; the index and said= make a few thousand
    assert calls[0] < 2 * len(rows), f"{calls[0]} matcher calls"
    assert took < PAGE_BOUND_S, f"GET /names took {took:.2f} s"  # a backstop for a disaster only


def test_the_box_is_trimmed(client, store):
    assert (
        _post(
            client, store, action="decide", speaker="Pell", known_from=None, box="  the clerk "
        ).status_code
        == 200
    )
    pell = next(x for x in names.current(store)[0]["speakers"] if x["speaker"] == "Pell")
    assert pell["box"] == "the clerk"


# Task 7: the queue item, the bible's link
def _names_items(client):
    return [i for i in client.get("/api/queue").json() if i.get("panel") == "names"]


def test_the_queue_points_at_the_names_page_for_a_chapter_waiting_on_a_speaker(client):
    (item,) = _names_items(client)
    assert item["reason"] == "names undecided: 1 speakers"
    assert item["url"] == "/names?filter=undecided&chapter=ch1" and item["rank"] == 5


def _out_of_date(client):
    return [i for i in _names_items(client) if "out of date" in i["reason"]]


def _ch1_file_mark(page):
    return page.split("ch1 names.json</span>")[1].split("</a>")[0]


def test_a_hand_edited_view_is_out_of_date_on_the_page_and_in_the_queue_until_rewritten(
    client, app_data, store
):
    # review I2: the rail showed the computed view as "written" whatever the file held
    assert _post(client, store, action="decide", speaker="Pell", known_from=None).status_code == 200
    assert not _out_of_date(client) and "out of date" not in client.get("/names").text
    view = app_data / "ch1" / "names.json"
    doc = json.loads(view.read_text("utf-8"))
    doc["speakers"] = [
        sp for sp in doc["speakers"] if sp["speaker"] != "Pell"
    ]  # Pell no longer guarded
    view.write_text(json.dumps(doc), "utf-8")
    page = client.get("/names").text
    assert "out of date: Rewrite" in _ch1_file_mark(page) and "href='#names-problem'" in page
    banner = page.split("id=names-problem")[1].split("</div>")[0]
    assert "hidden" not in banner.split(">")[0] and "ch1" in banner
    assert f"data-based-on='{_sha(store)}'" in banner and "id=names-rewrite" in banner
    (item,) = _out_of_date(client)
    assert (
        item["rank"] == 1 and item["url"] == "/names#names-problem" and item["scene"] == "ch1-s001"
    )
    assert _post(client, store, action="rewrite").status_code == 200
    assert not _out_of_date(client) and "written" in _ch1_file_mark(client.get("/names").text)


def test_a_missing_view_that_should_be_written_is_out_of_date(client, app_data, store):
    # a newly captured chapter, or a crash after the log row: the rail used to say "written" with no file
    assert _post(client, store, action="decide", speaker="Pell", known_from=None).status_code == 200
    (app_data / "ch1" / "names.json").unlink()
    assert "out of date" in _ch1_file_mark(client.get("/names").text)
    assert len(_out_of_date(client)) == 1


def test_a_leftover_file_for_a_withheld_view_is_out_of_date_too(client, app_data):
    # ch1 waits for Pell, so its file must be gone; a leftover one would let pass 2 run unguarded
    (app_data / "ch1" / "names.json").write_text(json.dumps(TODAY), "utf-8")
    reasons = [i["reason"] for i in _names_items(client)]
    assert any("out of date" in r for r in reasons) and "names undecided: 1 speakers" in reasons
    assert "out of date" in _ch1_file_mark(client.get("/names").text)


def test_no_names_queue_item_once_everyone_who_talks_is_decided(client, store):
    _post(client, store, action="decide", speaker="Pell", known_from=None)
    assert not _names_items(client)


def test_no_names_queue_item_without_a_table(app_data, store):
    assert names.current(store)[0] is not None
    assert not _names_items(_client(app_data, store, table=False))


def test_no_names_queue_item_without_a_record(data, store):
    write_table(data, ROWS)
    assert names.current(store)[0] is None and not _names_items(_client(data, store))


def test_the_queue_count_is_the_rows_the_link_shows(app_data, client, store):
    import re

    _add_joker(store)  # an undecided row in the record
    rec, _ = names.current(store)
    oswin = {"speaker": "Oswin", "box": "Oswin", "forms": [], "kind": "name", "known_from": "unset",
             "decided_by": "migrated"}  # fmt: skip
    store.add(names.SCOPE, names.TARGET, "set", {"record": {**rec, "speakers": rec["speakers"] + [oswin]},
              "change": {"action": "test"}})  # fmt: skip
    write_table(app_data, ROWS + [
        {"scene": "e01_007_001", "order": 3, "text": "Lamps again.", "speakerName": "Joker"},
        # Pell: a table speaker with no record row; Oswin: proposed as a role (box = speaker, never said)
        {"scene": "e01_008_001", "order": 6, "text": "Row on.", "speakerName": "Oswin"},
        {"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"}])  # fmt: skip
    (item,) = _names_items(client)
    page = client.get("/names").text
    assert "data-speaker='Oswin' data-group='role?'" in page  # a real role? row
    shown = [
        m
        for m in re.findall(
            r"<article class=nrow[^>]*data-speaker='([^']*)'[^>]*data-chapters='([^']*)'[^>]*data-unset=(\d)",
            page,
        )
        if m[2] == "1" and "ch1" in m[1].split()
    ]
    assert {m[0] for m in shown} == {"Joker", "Oswin", "Pell"}
    assert item["reason"] == f"names undecided: {len(shown)} speakers"


def test_a_broken_table_is_one_skipped_item_and_the_names_page_says_so(client, app_data):
    (app_data / "table" / "script-table.jsonl").write_text("{not json\n", "utf-8")
    r = client.get("/api/queue")
    assert r.status_code == 200
    (item,) = _names_items(client)
    assert (
        item["rank"] == 1
        and item["url"] == "/names"
        and item["reason"].startswith("names skipped:")
    )
    page = client.get("/names")
    assert page.status_code == 200 and "The script table can't be read:" in page.text
    assert "is not JSON" in page.text and "btn p" not in page.text


def test_a_gap_item_is_a_conflict_pill_on_the_queue_page(client, store):
    rec, _ = names.current(store)
    rec["speakers"][0]["known_from"] = {"event": "e01_099", "order": 77}
    store.add(names.SCOPE, names.TARGET, "set", {"record": rec, "change": {"action": "test"}})
    page = client.get("/").text
    pill = page.split("e01_099:77")[1].split("</span>")[0]
    assert "data-kind=conflict" in page.split("e01_099:77")[0].rsplit("<span class='pill", 1)[1]
    assert pill == " is in no scene of ch1" or pill.startswith(" is in no scene")


def test_the_queue_links_the_names_page_with_the_undecided_count(client):
    # the same count as the page's undecided filter (proposed roles included); here, the fixture's one speaker
    assert "<a class=btn href='/names'>Names &middot; 1 to decide</a>" in client.get("/").text


def test_the_names_item_is_a_new_pill_on_the_queue_page(client):
    page = client.get("/").text
    assert "names undecided: 1 speakers</span>" in page
    assert (
        "href='/names?filter=undecided&amp;chapter=ch1'" in page
        or "href='/names?filter=undecided&chapter=ch1'" in page
    )
    assert (
        page.split("names undecided")[0].rsplit("<span class='pill", 1)[1].count("data-kind=new")
        == 1
    )


def test_a_gap_in_a_chapters_scenes_is_one_item_to_the_names_page(client, store):
    rec, _ = names.current(store)
    rec["speakers"][0]["known_from"] = {
        "event": "e01_099",
        "order": 77,
    }  # Tamsin: an event no scene holds
    store.add(names.SCOPE, names.TARGET, "set", {"record": rec, "change": {"action": "test"}})
    (item,) = _names_items(client)
    assert item["reason"].startswith("names: Tamsin: e01_099:77") and item["url"] == "/names"
    assert item["rank"] == 1


def test_a_gap_reason_never_shows_the_protagonists_default_name():
    from fleet_review import namecands

    v = names.View(
        "ch1", None, "Joker: e01_001:3 is in no scene of ch1; Wren: e01_002:1 is in no scene of ch1"
    )
    (item,) = namecands.queue_items({"ch1": v}, {"ch1": "ch1-s001"}, {"Joker": "the protagonist"})
    assert "Joker" not in item.reason and item.reason.startswith(
        "names: the protagonist: e01_001:3"
    )
    assert "Wren: e01_002:1" in item.reason


def test_the_bible_card_says_when_the_name_is_known_and_links_to_its_row(client, app_data):
    from test_bible import draft

    draft(app_data / "ch1")
    (app_data / "ch1" / "names.json").write_text(
        json.dumps(TODAY), "utf-8"
    )  # the card reads the view
    page = client.get("/chapter/ch1/bible").text
    card = page.split("data-speaker='Tamsin'")[1].split("</article>")[0]
    assert "name known from:" in card and "/names#sp-" in card and "ch1 · ch1-s002 · 4" in card
    assert "<p class=known>" in card


SAVE_LATER = "<button type=button class='btn save-later' disabled>Save, decide later</button>"


def test_save_decide_later_stores_an_undecided_row_s_fields_and_it_stays_undecided(
    client, app_data, store
):
    # ADR 0087: an undecided name saves its box, forms and exact-case box without a moment
    pell = _article(client.get("/names").text, "Pell")
    assert "data-group='undecided'" in pell and SAVE_LATER in pell
    r = _post(
        client,
        store,
        action="edit",
        speaker="Pell",
        box="the clerk",
        forms=["Pell"],
        exact_case=True,
    )
    assert r.status_code == 200, r.text
    rec, row = names.current(store)
    assert next(x for x in rec["speakers"] if x["speaker"] == "Pell") == {
        "speaker": "Pell", "box": "the clerk", "forms": ["Pell"], "kind": "name", "known_from": "unset",
        "decided_by": "maintainer", "exact_case": True}  # fmt: skip
    assert row.value["change"] == {"action": "edit", "speaker": "Pell"} and r.json()[
        "recorded"
    ] == [row.id]
    page = client.get("/names").text
    pell = _article(page, "Pell")
    assert "data-group='undecided'" in pell and "checked" in _exact_box(pell)
    assert "waits for 1" in page.split("<div class=work>")[0]  # the queue still counts Pell
    assert not (
        app_data / "ch1" / "names.json"
    ).exists()  # ch1's view still waits for Pell's decision
    assert client.post(f"/api/correction/{row.id}/revert").status_code == 200  # Undo, like any edit
    assert "Pell" not in names.record_path(app_data).read_text("utf-8")


def test_a_proposed_role_s_hidden_name_buttons_hold_save_decide_later(app_data, client):
    write_table(app_data, ROWS + [
        {"scene": "e01_008_001", "order": 5, "text": "Thank you, Pell.", "speakerName": "Pell"},
        {"scene": "e01_008_001", "order": 6, "text": "Mind the rope.", "speakerName": "Bram"}])  # fmt: skip
    bram = _article(client.get("/names").text, "Bram")
    assert "data-group='role?'" in bram
    assert SAVE_LATER in bram.split("<span class='as-name' hidden>")[1].split("</span>")[0]
