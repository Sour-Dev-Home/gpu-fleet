"""scripts/backup-review.ps1 (ADR 0060), run for real under PowerShell with a stand-in for restic
(scripts/tests/fixtures/fake-restic.ps1) that records every call. What is pinned: the restic argv (no password on
it), the tank and GCS targets, the weekly forget (which must never touch the video snapshot), clear exits when restic
is missing or a target is unreachable, and the one-time video copy with its hash check.

The staging step really runs `fleet-review backup-stage` (through uv), so the staged files are the real selection."""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "backup-review.ps1"
FAKE = ROOT / "scripts" / "tests" / "fixtures" / "fake-restic.ps1"
PWSH = shutil.which("pwsh") or shutil.which("powershell")

pytestmark = [
    pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed"),
    pytest.mark.skipif(
        shutil.which("uv") is None, reason="uv runs fleet-review for the staging step"
    ),
]

SECRET = "test-sentinel-" + "ab" * 8  # built, not spelled out: a stand-in value for the password
TANK = "sftp:backup@host.invalid:/restic"
GCS = "gs:bucket-invalid:/review"
KEEP = [
    "ch1-s002/manifest.tsv",
    "ch1/borders.confirmed.json",
    "review/corrections.db",
]


@pytest.fixture
def world(tmp_path):
    data = tmp_path / "data"
    for rel in [*KEEP, "longplay.mkv", "ch1-s002/clips/a.mp4", "review/cache/proxy.mp4"]:
        path = data / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if rel != "review/corrections.db":
            path.write_bytes(b"x")
    db = sqlite3.connect(data / "review" / "corrections.db")
    db.execute("CREATE TABLE t (n INTEGER)")
    db.commit()
    db.close()
    (tmp_path / "state").mkdir()
    return tmp_path


def env_for(world, **extra):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("FLEET_BACKUP", "RESTIC", "FLEET_REVIEW")) and k != "FLEET_RESTIC"
    }
    env.update(
        FLEET_RESTIC=str(FAKE),
        FAKE_LOG=str(world / "calls.jsonl"),
        RESTIC_PASSWORD=SECRET,
        FLEET_BACKUP_TANK_REPO=TANK,
        FLEET_BACKUP_GCS_REPO=GCS,
    )
    env.update(extra)
    return env


def run(world, *args, **extra):
    argv = [
        PWSH,
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(SCRIPT),
        "-Data",
        str(world / "data"),
        "-StateDir",
        str(world / "state"),
        *args,
    ]
    return subprocess.run(
        argv, capture_output=True, text=True, check=False, env=env_for(world, **extra), timeout=300
    )


def calls(world) -> list[dict]:
    log = world / "calls.jsonl"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8-sig").splitlines() if line]


def verbs(world, repo=None) -> list[str]:
    return [
        c["args"][0] if c["args"][0] != "cat" else "cat config"
        for c in calls(world)
        if repo is None or c["repo"] == repo
    ]


def test_restic_missing_exits_3_and_prints_the_winget_command(world):
    p = run(world, FLEET_RESTIC=str(world / "no-such-restic"))
    assert p.returncode == 3
    assert "winget install restic.restic" in p.stderr + p.stdout
    assert calls(world) == []


def test_a_target_without_its_repository_setting_exits_2(world):
    p = run(world, FLEET_BACKUP_TANK_REPO="")
    assert p.returncode == 2
    assert "FLEET_BACKUP_TANK_REPO" in p.stderr + p.stdout
    assert calls(world) == []


def test_tank_backup_stages_only_the_small_files_and_tags_them(world):
    p = run(world)
    assert p.returncode == 0, p.stderr + p.stdout
    backup = next(c for c in calls(world) if c["args"][0] == "backup")
    assert backup["staged"] == sorted([*KEEP, ".fleet-backup-stage"])  # no footage, clip or proxy
    assert backup["repo"] == TANK
    assert backup["args"].count("--tag") >= 1 and "review" in backup["args"]
    assert verbs(world)[:2] == ["cat config", "backup"]  # reachability before any work


def test_the_password_is_never_on_the_command_line(world):
    run(world, "-Target", "all")
    cs = calls(world)
    assert cs
    for c in cs:
        assert SECRET not in " ".join(c["args"])
        assert not any(a in ("--password", "-p", "--password-file") for a in c["args"])
        assert c["password"] == SECRET  # it reaches restic through the environment
    text = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"--password\b", text.replace("--password-command", ""))


def test_the_repository_is_set_in_the_environment_per_target(world):
    run(world, "-Target", "all")
    assert [c["repo"] for c in calls(world) if c["args"][0] == "backup"] == [TANK, GCS]


def test_both_targets_get_the_same_small_files_and_the_gcs_one_gets_no_video(world):
    run(world, "-Target", "all")
    staged = [c["staged"] for c in calls(world) if c["args"][0] == "backup"]
    assert staged[0] == staged[1]
    gcs_backups = [c for c in calls(world) if c["repo"] == GCS and c["args"][0] == "backup"]
    assert gcs_backups
    assert not any("video" in c["args"] or "staged" not in c for c in gcs_backups)
    assert not any(s.endswith((".mkv", ".mp4")) for s in gcs_backups[0]["staged"])


def test_the_sftp_key_is_passed_as_an_option_not_in_the_repository_string(world):
    run(world, FLEET_BACKUP_SSH_KEY=str(world / "id_backup"))
    first = calls(world)[0]["args"]
    opt = first[first.index("-o") + 1]
    assert opt.startswith("sftp.args=") and "IdentitiesOnly=yes" in opt and "BatchMode=yes" in opt
    assert "id_backup" in opt


def test_forget_runs_weekly_with_the_decided_retention_and_spares_the_video(world):
    run(world)
    forget = next(c["args"] for c in calls(world) if c["args"][0] == "forget")
    joined = " ".join(forget)
    for flag in ("--keep-daily 7", "--keep-weekly 8", "--keep-monthly 12", "--prune"):
        assert flag in joined
    assert "--tag review" in joined  # only review snapshots are thinned
    assert "--keep-tag video" in joined  # belt and braces for the one-time video snapshot
    # a second run the same week does not forget again
    (world / "calls.jsonl").unlink()
    run(world)
    assert "forget" not in verbs(world)
    # a week later it does
    marker = next((world / "state").glob("last-forget-tank*"))
    old = time.time() - 8 * 86400
    os.utime(marker, (old, old))
    (world / "calls.jsonl").unlink()
    run(world)
    assert "forget" in verbs(world)


def test_a_failed_backup_does_not_forget_or_move_the_weekly_marker(world):
    p = run(world, FAKE_FAIL_REPO=TANK)
    assert p.returncode != 0
    assert "forget" not in verbs(world)
    assert not list((world / "state").glob("last-forget-*"))


@pytest.mark.parametrize(("code", "hint"), [(10, "-Init"), (12, "password"), (1, "reach")])
def test_unreachable_target_exits_4_with_a_clear_message_and_no_backup(world, code, hint):
    p = run(world, FAKE_CAT_EXIT=str(code))
    assert p.returncode == 4
    assert hint in (p.stderr + p.stdout)
    assert "backup" not in verbs(world)


def test_all_still_backs_up_the_other_target_when_one_is_down_but_exits_non_zero(world):
    p = run(world, "-Target", "all", FAKE_FAIL_REPO=TANK)
    assert p.returncode != 0
    assert [c["repo"] for c in calls(world) if c["args"][0] == "backup"] == [TANK, GCS]


def test_init_creates_the_repository_only_when_there_is_none(world):
    run(world, "-Init", FAKE_CAT_EXIT="10")
    assert verbs(world) == ["cat config", "init"]
    (world / "calls.jsonl").unlink()
    run(world, "-Init")
    assert verbs(world) == ["cat config"]


def test_check_runs_restic_check_and_lists_the_latest_snapshot(world):
    p = run(world, "-Check")
    assert p.returncode == 0, p.stderr
    assert verbs(world) == ["cat config", "check", "snapshots"]


@pytest.fixture
def video(world):
    path = world / "longplay-fixture.mkv"
    path.write_bytes(os.urandom(4096))
    return path


def sha(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_video_goes_to_the_tank_only_with_its_hash_before_and_after(world, video):
    p = run(world, "-Video", str(video), FAKE_VIDEO_SRC=str(video))
    assert p.returncode == 0, p.stderr + p.stdout
    assert p.stdout.count(sha(video)) >= 3  # before, after, restored
    cs = calls(world)
    backup = next(c for c in cs if c["args"][0] == "backup")
    assert backup["repo"] == TANK and "video" in backup["args"]
    assert {c["repo"] for c in cs} == {TANK}
    assert "forget" not in verbs(world)  # the one-time copy never thins anything
    assert "restore" in verbs(world)


def test_video_restore_that_differs_fails_loudly(world, video):
    p = run(world, "-Video", str(video), FAKE_VIDEO_SRC=str(video), FAKE_VIDEO_CORRUPT="1")
    assert p.returncode == 1
    assert "differs" in p.stderr + p.stdout


def test_video_to_gcs_is_refused(world, video):
    p = run(world, "-Video", str(video), "-Target", "gcs")
    assert p.returncode == 2
    assert calls(world) == []


def test_a_missing_video_file_exits_2(world):
    p = run(world, "-Video", str(world / "nope.mkv"))
    assert p.returncode == 2
    assert calls(world) == []


def test_the_plaintext_stage_folder_is_deleted_after_a_good_run(world):
    p = run(world)
    assert p.returncode == 0, p.stderr + p.stdout
    assert any(c["args"][0] == "backup" for c in calls(world))  # it was there to be backed up
    assert not (world / "state" / "stage").exists()


def test_the_plaintext_stage_folder_is_deleted_after_a_failed_run_too(world):
    p = run(world, FAKE_FAIL_REPO=TANK)
    assert p.returncode != 0
    assert not (world / "state" / "stage").exists()
