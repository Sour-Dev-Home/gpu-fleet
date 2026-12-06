"""The corrections log: one append-only SQLite table (ADR 0046, spec section 1).

Machine outputs are never changed. A person's decision is one row: `set` (a new value), `confirm` (the value seen
is right) or `revert` (undo one earlier row). The effective value of a (scene, target) is its latest row that no
revert undid. Triggers refuse UPDATE and DELETE (PostgreSQL would REVOKE them from the app's role instead).
"""

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

KINDS = ("set", "confirm", "revert")

SCHEMA = """
CREATE TABLE IF NOT EXISTS correction (
  id         INTEGER PRIMARY KEY,
  made_at    TEXT NOT NULL,
  scene      TEXT NOT NULL,
  target     TEXT NOT NULL,
  kind       TEXT NOT NULL CHECK (kind IN ('set', 'confirm', 'revert')),
  value      TEXT NOT NULL,
  based_on   TEXT,
  producer   TEXT,
  reason     TEXT,
  supersedes INTEGER REFERENCES correction(id),
  CHECK ((kind = 'revert') = (supersedes IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS correction_scene_target ON correction (scene, target, id);
CREATE TRIGGER IF NOT EXISTS correction_no_update BEFORE UPDATE ON correction
BEGIN SELECT RAISE(ABORT, 'corrections are append-only'); END;
CREATE TRIGGER IF NOT EXISTS correction_no_delete BEFORE DELETE ON correction
BEGIN SELECT RAISE(ABORT, 'corrections are append-only'); END;
"""

COLUMNS = "id, made_at, scene, target, kind, value, based_on, producer, reason, supersedes"


@dataclass(frozen=True)
class Correction:
    id: int
    made_at: str
    scene: str
    target: str
    kind: str
    value: Any
    based_on: str | None
    producer: str | None
    reason: str | None
    supersedes: int | None


def _row(r: tuple) -> Correction:
    return Correction(r[0], r[1], r[2], r[3], r[4], json.loads(r[5]), *r[6:])


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None: autocommit; each INSERT is its own transaction. check_same_thread=False with a
        # lock: FastAPI runs sync endpoints on a thread pool.
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(SCHEMA)
        self._lock = threading.Lock()

    def close(self) -> None:
        """Windows will not delete the file while a connection holds it (the demo resets its log)."""
        self._db.close()

    def add(
        self,
        scene: str,
        target: str,
        kind: str,
        value: Any,
        *,
        based_on: str | None = None,
        producer: str | None = None,
        reason: str | None = None,
        supersedes: int | None = None,
    ) -> Correction:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}, not {kind!r}")
        made_at = datetime.now(UTC).isoformat(timespec="seconds")
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO correction (made_at, scene, target, kind, value, based_on, producer, reason,"
                " supersedes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    made_at,
                    scene,
                    target,
                    kind,
                    json.dumps(value),
                    based_on,
                    producer,
                    reason,
                    supersedes,
                ),
            )
            new_id = cur.lastrowid
        return self.get(new_id)

    def revert(self, correction_id: int, reason: str | None = None) -> Correction:
        c = self.get(correction_id)
        if c is None:
            raise KeyError(correction_id)
        if c.kind == "revert":
            raise ValueError("a revert cannot be reverted; make a new correction instead")
        if any(x.kind == "revert" and x.supersedes == c.id for x in self.history(c.scene)):
            raise ValueError(f"correction {c.id} is already reverted")
        return self.add(c.scene, c.target, "revert", None, reason=reason, supersedes=c.id)

    def get(self, correction_id: int) -> Correction | None:
        with self._lock:
            r = self._db.execute(
                f"SELECT {COLUMNS} FROM correction WHERE id = ?", (correction_id,)
            ).fetchone()
        return _row(r) if r else None

    def history(self, scene: str | None = None) -> list[Correction]:
        sql = f"SELECT {COLUMNS} FROM correction"
        args: tuple = ()
        if scene is not None:
            sql += " WHERE scene = ?"
            args = (scene,)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY id", args).fetchall()
        return [_row(r) for r in rows]

    def latest(self, target_prefix: str = "") -> Correction | None:
        """The newest row, or the newest whose target starts with target_prefix (a literal prefix, not a pattern)."""
        with self._lock:
            r = self._db.execute(
                f"SELECT {COLUMNS} FROM correction WHERE substr(target, 1, ?) = ? ORDER BY id DESC LIMIT 1",
                (len(target_prefix), target_prefix),
            ).fetchone()
        return _row(r) if r else None

    def effective(self, scene: str, target: str) -> Correction | None:
        rows = [c for c in self.history(scene) if c.target == target]
        undone = {c.supersedes for c in rows if c.kind == "revert"}
        live = [c for c in rows if c.kind != "revert" and c.id not in undone]
        return live[-1] if live else None
