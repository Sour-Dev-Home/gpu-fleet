"""Review backups (ADR 0060): which files are backed up, a consistent SQLite snapshot, the export hook.

Made-up names and a few bytes only; nothing here is footage."""

import sqlite3
import subprocess
from pathlib import Path

import pytest
from fleet_review import backup, cli


def touch(root: Path, rel: str, text: str = "{}") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def tree(tmp_path):
    data = tmp_path / "data"
    keep = [
        "review/corrections.db",
        "ch1/borders.confirmed.json",
        "ch2/borders.confirmed.json",
        "ch1-s002/manifest.tsv",
        "ch1-s002/pass1-jobs.json",
        "ch1-s002/pass1/001-1.json",
        "ch1-s002/pass1/002-1.json",
        "ch1-s002/card-draft.json",
        "ch1-s002/card.json",
    ]
    skip = [
        "longplay.mkv",
        "ch1-s002/clips/aaaa.mp4",
        "ch1-s002/pass1/001-1.tmp",
        "review/cache/proxy-v1.mp4",
        "review/cache/preview.json",
        "review/corrections.db-wal",
        "review/corrections.db-shm",
        "ch1/ch1.proxy.mp4",
        "ch1/notes.txt",
        "table/script-table.jsonl",
    ]
    for rel in keep + skip:
        if rel != "review/corrections.db":
            touch(data, rel, "x")
    db = sqlite3.connect(data / "review" / "corrections.db")
    db.execute("CREATE TABLE t (n INTEGER)")
    db.commit()
    db.close()
    return data, set(keep), set(skip)


def test_selects_the_review_work_and_small_json_only(tree):
    data, keep, skip = tree
    picked = {p.as_posix() for p in backup.select_files(data)}
    assert picked == keep
    assert not picked & skip


def test_selection_ignores_links_that_leave_the_data_folder(tree, tmp_path):
    data, _, _ = tree
    outside = touch(tmp_path / "elsewhere", "borders.confirmed.json", "secret")
    link = data / "ch9"
    try:
        link.symlink_to(outside.parent, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlink right on this machine")
    assert not any(p.parts[0] == "ch9" for p in backup.select_files(data))


def make_wal_db(path: Path) -> sqlite3.Connection:
    """A database whose newest committed rows live only in the -wal file (a raw copy of the .db loses them)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA wal_autocheckpoint=0")
    db.execute("CREATE TABLE IF NOT EXISTS t (n INTEGER)")
    return db


def test_snapshot_has_rows_that_are_only_in_the_wal(tmp_path):
    src = tmp_path / "live" / "corrections.db"
    db = make_wal_db(src)
    for n in range(50):
        db.execute("INSERT INTO t VALUES (?)", (n,))
    out = tmp_path / "snap.db"
    backup.snapshot_db(src, out)
    raw = tmp_path / "raw.db"
    raw.write_bytes(src.read_bytes())
    snap = sqlite3.connect(out)
    assert snap.execute("SELECT count(*) FROM t").fetchone()[0] == 50
    assert snap.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    # the thing the snapshot exists to avoid: a raw copy of a live database is missing them
    rawdb = sqlite3.connect(raw)
    try:
        assert rawdb.execute("SELECT count(*) FROM t").fetchone()[0] < 50
    except sqlite3.DatabaseError:
        pass  # a raw copy may also be unreadable; either way it is not a backup
    db.close()


def test_snapshot_is_consistent_while_another_connection_writes(tmp_path):
    src = tmp_path / "live" / "corrections.db"
    db = make_wal_db(src)
    db.execute("BEGIN")
    for n in range(2000):
        db.execute("INSERT INTO t VALUES (?)", (n,))
    db.execute("COMMIT")
    writer = sqlite3.connect(src, isolation_level=None)
    writes = []

    def write_mid_backup(status, remaining, total):
        # A write by another connection makes SQLite restart a stepped backup, so stop after a few writes.
        if len(writes) < 5:
            writer.execute("INSERT INTO t VALUES (?)", (10_000 + len(writes),))
            writes.append(len(writes))

    out = tmp_path / "snap.db"
    backup.snapshot_db(src, out, progress=write_mid_backup, pages=1)
    assert writes, "the backup never ran in steps, so nothing was written during it"
    snap = sqlite3.connect(out)
    assert snap.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    seen = snap.execute("SELECT count(*) FROM t").fetchone()[0]
    assert 2000 <= seen <= 2000 + len(writes)  # a clean point in time, never a torn page


def test_stage_copies_selection_and_a_snapshot(tree, tmp_path):
    data, keep, _ = tree
    db = make_wal_db(data / "review" / "corrections.db")
    db.execute("INSERT INTO t VALUES (1)")
    stage = tmp_path / "stage"
    staged = backup.stage(data, stage)
    assert {p.as_posix() for p in staged} == keep
    assert sorted(
        p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file()
    ) == sorted(keep | {backup.MARKER})
    snap = sqlite3.connect(stage / "review" / "corrections.db")
    assert snap.execute("SELECT count(*) FROM t").fetchone()[0] == 1
    db.close()


def test_stage_replaces_the_last_run_and_refuses_a_folder_that_is_not_its_own(tree, tmp_path):
    data, _, _ = tree
    stage = tmp_path / "stage"
    backup.stage(data, stage)
    (stage / "ch1" / "old.json").write_text("stale")
    backup.stage(data, stage)
    assert not (stage / "ch1" / "old.json").exists()
    other = tmp_path / "precious"
    touch(other, "thesis.docx", "mine")
    with pytest.raises(backup.BackupError):
        backup.stage(data, other)
    assert (other / "thesis.docx").exists()
    with pytest.raises(backup.BackupError):
        backup.stage(data, data)  # staging into the data folder itself


def test_stage_without_a_database_still_backs_up_the_json(tmp_path):
    data = tmp_path / "data"
    touch(data, "ch1/borders.confirmed.json")
    staged = backup.stage(data, tmp_path / "stage")
    assert [p.as_posix() for p in staged] == ["ch1/borders.confirmed.json"]


# --- the export hook ---


def completed(code):
    return lambda argv, **kw: subprocess.CompletedProcess(argv, code)


def test_hook_does_nothing_without_the_flag(tmp_path):
    calls = []
    backup.after_export(tmp_path, {}, run=lambda *a, **k: calls.append(a))
    assert calls == []


def test_hook_runs_the_script_for_the_tank_when_flagged(tmp_path):
    calls = []
    env = {backup.HOOK_ENV: "scripts/backup-review.ps1"}
    backup.after_export(
        tmp_path,
        env,
        run=lambda argv, **k: calls.append(argv) or subprocess.CompletedProcess(argv, 0),
    )
    (argv,) = calls
    assert argv[-4:] == ["-Target", "tank", "-Data", str(tmp_path)]
    assert "scripts/backup-review.ps1" in argv


@pytest.mark.parametrize(
    "run",
    [
        completed(4),
        lambda argv, **kw: (_ for _ in ()).throw(FileNotFoundError("pwsh")),
        lambda argv, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(argv, 1)),
    ],
)
def test_a_failed_backup_only_warns(tmp_path, run, capsys):
    backup.after_export(tmp_path, {backup.HOOK_ENV: "b.ps1"}, run=run)
    err = capsys.readouterr().err
    assert "backup" in err and "export itself succeeded" in err


def test_export_succeeds_and_warns_when_the_backup_fails(tmp_path, monkeypatch, capsys):
    (tmp_path / "ch1").mkdir()
    monkeypatch.setenv(backup.HOOK_ENV, "b.ps1")
    monkeypatch.setattr(subprocess, "run", completed(4))
    assert cli.main(["export", "--data", str(tmp_path)]) == 0
    assert "export itself succeeded" in capsys.readouterr().err


def test_export_does_not_back_up_when_it_fails(tmp_path, monkeypatch):
    monkeypatch.setenv(backup.HOOK_ENV, "b.ps1")
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(cli, "export", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        cli.main(["export", "--data", str(tmp_path)])
    assert calls == []


def test_cli_stage_command(tree, tmp_path, capsys):
    data, keep, _ = tree
    sqlite3.connect(data / "review" / "corrections.db").close()
    stage = tmp_path / "stage"
    assert cli.main(["backup-stage", "--data", str(data), "--out", str(stage)]) == 0
    assert f"{len(keep)} file(s)" in capsys.readouterr().out
    assert (stage / "ch1" / "borders.confirmed.json").exists()


def picked_names(data: Path) -> set[str]:
    return {p.as_posix() for p in backup.select_files(data)}


def test_hand_drafts_and_hand_made_files_are_picked(tmp_path):
    data = tmp_path / "data"
    touch(data, "ch1-s009/pass2-draft.json", '{"entries": []}')
    touch(data, "ch1-s009/pass2.hand.json", '{"producer": "hand", "entries": []}')
    touch(data, "ch1-s009/pass2.json", '{"producer": "hand", "entries": []}')
    assert picked_names(data) == {
        "ch1-s009/pass2-draft.json",
        "ch1-s009/pass2.hand.json",
        "ch1-s009/pass2.json",
    }


def test_the_editor_s_numbered_kept_files_and_seen_record_are_picked(tmp_path):
    data = tmp_path / "data"  # ADR 0147: each can be the only copy of hand work
    names = {
        "pass2-draft.seen.json",
        "pass2-draft.old.json",
        "pass2-draft.old-2.json",
        "pass2.hand-2.json",
        "pass2.hand-13.json",
        "pass2.before-hand.json",  # can be the only copy of an approved model file
        "pass2.before-hand-2.json",
    }
    for name in names:
        touch(data, f"ch1-s009/{name}", "{}")
    assert picked_names(data) == {f"ch1-s009/{name}" for name in names}


def test_model_made_pass2_files_are_not_picked(tmp_path):
    data = tmp_path / "data"
    touch(data, "ch1-s009/pass2.json", '{"entries": []}')
    touch(data, "ch1-s010/pass2.json", '{"producer": "model-x", "entries": []}')
    touch(data, "ch1-s009/pass2.failed.json", '{"entries": []}')
    touch(
        data, "ch1-s009/pass2.failed-before-hand.json", '{"entries": []}'
    )  # a Use's aside (ADR 0100)
    assert picked_names(data) == set()


@pytest.mark.parametrize(
    "text", ["{not json", "[]", '["producer", "hand"]', '"hand"', "[" * 100000]
)
def test_a_pass2_file_that_is_not_a_json_object_is_not_picked(tmp_path, text):
    data = tmp_path / "data"
    touch(data, "ch1-s009/pass2.json", text)
    assert picked_names(data) == set()


def test_an_unreadable_pass2_file_is_not_picked(tmp_path):
    data = tmp_path / "data"
    (data / "ch1-s009").mkdir(parents=True)
    (data / "ch1-s009" / "pass2.json").write_bytes(b"\xff\xfe\x00\x80")
    assert picked_names(data) == set()
