import sqlite3

import pytest
from fleet_review.store import Store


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
