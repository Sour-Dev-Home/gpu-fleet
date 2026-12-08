import sqlite3

import pytest
from fleet_review.store import StaleUndo, Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "review" / "corrections.db")


def test_add_and_effective(store):
    c = store.add("ch1-s002", "border.end", "set", 41.583, based_on="abc", producer="manifest")
    assert c.id == 1 and c.value == 41.583 and c.kind == "set" and c.made_at.endswith("+00:00")
    assert store.effective("ch1-s002", "border.end") == c
    assert store.effective("ch1-s002", "border.start") is None


def test_latest_correction_wins(store):
    store.add("s", "border.end", "set", 1.0)
    second = store.add("s", "border.end", "confirm", 2.0)
    assert store.effective("s", "border.end") == second


def test_update_and_delete_are_refused(store, tmp_path):
    store.add("s", "border.end", "set", 1.0)
    db = sqlite3.connect(tmp_path / "review" / "corrections.db")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("UPDATE correction SET value = '2'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("DELETE FROM correction")


def test_unknown_kind_is_refused(store):
    with pytest.raises(ValueError):
        store.add("s", "border.end", "edit", 1.0)


def test_revert_restores_the_previous_value(store):
    first = store.add("s", "border.end", "set", 1.0)
    second = store.add("s", "border.end", "set", 2.0)
    r = store.revert(second.id, reason="slipped")
    assert r.kind == "revert" and r.supersedes == second.id and r.target == "border.end"
    assert store.effective("s", "border.end") == first
    store.revert(first.id)
    assert store.effective("s", "border.end") is None


def test_revert_of_an_older_correction_keeps_the_newer(store):
    first = store.add("s", "border.end", "set", 1.0)
    second = store.add("s", "border.end", "set", 2.0)
    store.revert(first.id)
    assert store.effective("s", "border.end") == second


def test_a_revert_cannot_be_reverted_or_repeated(store):
    c = store.add("s", "border.end", "set", 1.0)
    r = store.revert(c.id)
    with pytest.raises(ValueError):
        store.revert(r.id)
    with pytest.raises(ValueError):
        store.revert(c.id)
    with pytest.raises(KeyError):
        store.revert(999)


def test_history_and_latest_survive_a_reopen(store, tmp_path):
    store.add("a", "border.end", "set", 1.0)
    store.add("b", "card", "confirm", {"setting": "x"})
    again = Store(tmp_path / "review" / "corrections.db")
    assert [c.scene for c in again.history()] == ["a", "b"]
    assert [c.scene for c in again.history("b")] == ["b"]
    assert again.latest().value == {"setting": "x"}


def test_add_many_writes_every_row_in_order_with_one_time(store):
    got = store.add_many(
        [
            {
                "scene": "s",
                "target": "pass2",
                "kind": "set",
                "value": {"a": 1},
                "based_on": "h",
                "producer": "m",
            },
            {
                "scene": "s",
                "target": "pass2.verdict",
                "kind": "set",
                "value": {"b": 2},
                "based_on": "h",
            },
        ]
    )
    assert [c.target for c in got] == ["pass2", "pass2.verdict"] and got[0].id < got[1].id
    assert got[0].made_at == got[1].made_at and got[0].producer == "m" and got[1].producer is None
    assert store.history("s") == got


def test_add_many_leaves_no_row_when_one_fails_mid_list(store):
    # the second row breaks the table's CHECK (only a revert supersedes): the first must not stay
    with pytest.raises(sqlite3.IntegrityError):
        store.add_many(
            [
                {"scene": "s", "target": "pass2", "kind": "set", "value": 1},
                {
                    "scene": "s",
                    "target": "pass2.verdict",
                    "kind": "set",
                    "value": 2,
                    "supersedes": 1,
                },
            ]
        )
    assert store.history() == []
    store.add("s", "pass2", "set", 1)  # the connection still works after the rollback
    assert len(store.history()) == 1


def test_add_many_rolls_back_when_commit_itself_fails(store):
    real = store._db

    class FailCommitOnce:
        failed = False

        def execute(self, sql, *a):
            if sql == "COMMIT" and not self.failed:
                self.failed = True
                raise sqlite3.OperationalError("disk I/O error")
            return real.execute(sql, *a)

        def __getattr__(self, name):
            return getattr(real, name)

    store._db = FailCommitOnce()
    with pytest.raises(sqlite3.OperationalError):
        store.add_many([{"scene": "s", "target": "a", "kind": "set", "value": 1}])
    assert store.history() == []
    store.add("s", "pass2", "set", 1)  # no transaction left open on the only connection
    assert len(store.history()) == 1


def test_add_many_leaves_no_row_when_a_value_cannot_be_stored(store):
    with pytest.raises(TypeError):
        store.add_many(
            [
                {"scene": "s", "target": "a", "kind": "set", "value": 1},
                {"scene": "s", "target": "b", "kind": "set", "value": object()},
            ]
        )
    assert store.history() == []


def test_add_many_refuses_an_unknown_kind_before_writing(store):
    with pytest.raises(ValueError):
        store.add_many(
            [
                {"scene": "s", "target": "a", "kind": "set", "value": 1},
                {"scene": "s", "target": "b", "kind": "edit", "value": 2},
            ]
        )
    assert store.history() == []


def test_undo_revert_copies_the_reverted_row(store):
    # ADR 0093 (amends 0046): Undo of a Revert is a new row copying the reverted one; append-only, no new kind
    c = store.add(
        "ch1-s001", "border.start", "set", 274.0, based_on="abc", producer="me", reason="why"
    )
    r = store.revert(c.id)
    u = store.undo_revert(r.id)
    assert (u.scene, u.target, u.kind, u.value, u.based_on, u.producer) == (
        "ch1-s001",
        "border.start",
        "set",
        274.0,
        "abc",
        "me",
    )
    assert u.reason == f"undoes revert #{r.id}" and u.supersedes is None and u.id > r.id
    assert store.effective("ch1-s001", "border.start").id == u.id


def test_undo_revert_refuses_a_revert_that_is_not_the_newest_on_its_target(store):
    c = store.add("ch1-s001", "border.start", "set", 274.0)
    r = store.revert(c.id)
    store.add("ch1-s001", "border.start", "set", 275.0)
    with pytest.raises(StaleUndo):
        store.undo_revert(r.id)
    assert store.effective("ch1-s001", "border.start").value == 275.0  # nothing written


def test_undo_revert_looks_only_at_its_own_scene_and_target(store):
    c = store.add("ch1-s001", "border.start", "set", 274.0)
    r = store.revert(c.id)
    store.add("ch1-s001", "border.end", "set", 400.0)
    store.add("ch1-s002", "border.start", "set", 10.0)
    assert store.undo_revert(r.id).value == 274.0


def test_undo_revert_refuses_a_non_revert_a_missing_row_and_a_second_undo(store):
    c = store.add("ch1-s001", "border.start", "set", 274.0)
    with pytest.raises(ValueError):
        store.undo_revert(c.id)
    with pytest.raises(KeyError):
        store.undo_revert(99999)
    r = store.revert(c.id)
    store.undo_revert(r.id)
    with pytest.raises(StaleUndo):  # the copy is the newest row now
        store.undo_revert(r.id)
