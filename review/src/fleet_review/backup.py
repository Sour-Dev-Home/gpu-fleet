"""Review backups (ADR 0060): pick the irreplaceable small files, snapshot the corrections log, stage them.

scripts/backup-review.ps1 runs `fleet-review backup-stage` and hands the staged folder to restic. What is picked is an
allow-list (never "everything but footage"): the corrections log, the confirmed borders, the cut manifests, the pass 1
job records and results, and the card files. Footage clips, proxies and the preview cache can never match."""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

MARKER = ".fleet-backup-stage"  # a stage folder is only ever emptied when it carries this
HOOK_ENV = (
    "FLEET_REVIEW_BACKUP_SCRIPT"  # set it to scripts/backup-review.ps1 to back up after each export
)
HOOK_TIMEOUT = 600  # seconds; a backup that hangs must not hold the export open
DB = Path("review") / "corrections.db"

# <data>/<folder>/<file>: a chapter folder (ch1) or a scene folder (ch1-s002)
FOLDER_FILES = re.compile(
    r"borders\.confirmed\.json|manifest\.tsv|pass1-jobs\.json|card-draft\.json|card\.json"
    # hand work (ADR 0100): the editor's draft and the set-aside hand files (ADR 0147 numbers them)
    r"|pass2-draft\.json|pass2\.hand(-[0-9]+)?\.json"
    # ADR 0147: what the draft has seen, the drafts Start again kept, and the model's files a Use replaced. One of
    # those can be the only copy of a file approved on its Pass 2 page
    r"|pass2-draft\.seen\.json|pass2-draft\.old(-[0-9]+)?\.json|pass2\.before-hand(-[0-9]+)?\.json"
)
HAND_MADE = "pass2.json"  # picked only when it says producer "hand"; a model-made one is made again by a re-run
PASS1_RESULT = re.compile(
    r"[0-9]{3,4}-[0-9]{1,4}\.json"
)  # <shot>-<piece>.json, as in fleet_broker.results


class BackupError(Exception):
    pass


def _inside(root: Path, path: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root)
    except OSError:
        return False


def _entries(folder: Path) -> list[os.DirEntry]:
    try:
        with os.scandir(folder) as it:
            return sorted(it, key=lambda e: e.name)
    except OSError:
        return []


def _is_hand_made(path: Path) -> bool:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):  # Unicode/JSON decode errors are ValueErrors
        return False
    return isinstance(doc, dict) and doc.get("producer") == "hand"


def select_files(data: Path) -> list[Path]:
    """Paths relative to `data`, in order. A link that leaves `data` is never followed."""
    root = data.resolve()
    picked: list[Path] = []
    if (root / DB).is_file():
        picked.append(DB)
    for folder in _entries(root):
        if folder.name == "review" or not folder.is_dir() or not _inside(root, Path(folder.path)):
            continue
        for item in _entries(Path(folder.path)):
            if (
                item.is_file()
                and FOLDER_FILES.fullmatch(item.name)
                or item.name == HAND_MADE
                and item.is_file()
                and _is_hand_made(Path(item.path))
            ):
                picked.append(Path(folder.name) / item.name)
            elif item.name == "pass1" and item.is_dir() and _inside(root, Path(item.path)):
                picked += [
                    Path(folder.name) / "pass1" / r.name
                    for r in _entries(Path(item.path))
                    if r.is_file() and PASS1_RESULT.fullmatch(r.name)
                ]
    return picked


def snapshot_db(
    src: Path,
    dst: Path,
    progress: Callable[[int, int, int], None] | None = None,
    pages: int = -1,
) -> None:
    """A consistent copy of a database that may be open and written: SQLite's online backup API, which reads the
    -wal file too. A raw copy of the .db file of a live database can be torn or miss committed rows."""
    source = sqlite3.connect(src)
    try:
        target = sqlite3.connect(dst)
        try:
            source.backup(target, pages=pages, progress=progress)
            verdict = target.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            target.close()
    finally:
        source.close()
    if verdict != "ok":
        raise BackupError(f"the snapshot of {src.name} failed SQLite's integrity check: {verdict}")


def stage(data: Path, out: Path) -> list[Path]:
    """Empty `out` (only if this function made it), then copy the selection into it, the log as a snapshot."""
    data_root, out_root = data.resolve(), out.resolve()
    if (
        out_root == data_root
        or data_root.is_relative_to(out_root)
        or out_root.is_relative_to(data_root)
    ):
        raise BackupError("the stage folder and the data folder must be separate folders")
    if out_root.exists():
        if not out_root.is_dir() or (any(out_root.iterdir()) and not (out_root / MARKER).exists()):
            raise BackupError(
                f"{out} is not an empty folder or a previous stage folder; refusing to empty it"
            )
        shutil.rmtree(out_root)
    out_root.mkdir(parents=True)
    (out_root / MARKER).write_text(
        "made by fleet-review backup-stage; emptied on each run\n", encoding="utf-8"
    )
    picked = select_files(data_root)
    for rel in picked:
        target = out_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if rel == DB:
            snapshot_db(data_root / rel, target)
        else:
            shutil.copy2(data_root / rel, target)
    return picked


def after_export(
    data: Path,
    env: Mapping[str, str],
    run: Callable[..., subprocess.CompletedProcess] | None = None,
) -> None:
    """Back up to the tank after a successful export, only when HOOK_ENV names the script. Never raises: the
    export has already written its files, and a backup that cannot run (PC off the network, restic missing)
    is a warning, not a failed export."""
    script = env.get(HOOK_ENV)
    if not script:
        return
    shell = shutil.which("pwsh") or shutil.which("powershell") or "pwsh"
    argv = [
        shell,
        "-NoProfile",
        "-NonInteractive",
        "-File",
        script,
        "-Target",
        "tank",
        "-Data",
        str(data),
    ]
    try:
        done = (run or subprocess.run)(argv, check=False, timeout=HOOK_TIMEOUT)
        problem = f"exit code {done.returncode}" if done.returncode else ""
    except (OSError, subprocess.SubprocessError) as e:
        problem = f"{type(e).__name__}: {e}"
    if problem:
        print(
            f"fleet-review: WARNING: the review backup did not run cleanly ({problem}); the export itself "
            "succeeded. Run scripts/backup-review.ps1 -Check to see why.",
            file=sys.stderr,
        )
