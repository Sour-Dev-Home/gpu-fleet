"""Progress reports for a running agent job (ADR 0129): every few minutes the worker copies `<job id>.progress.json` to
the submitter's inbox over the same tailnet path as the hand-back. Metadata only: counts, the last tool's name, the
current to-do's title, commit and file counts. Never file contents, tool inputs or outputs, the brief, or model text
other than the to-do title. A failed build or copy warns once and is skipped: it never touches the job."""

import json
import logging
import os
import re
import subprocess
import threading
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)
_TOOL_UNSAFE = re.compile(r"[^A-Za-z0-9_:.-]")

PROGRESS_SCHEMA = "agent-progress-v1"
INTERVAL_SECONDS = 300.0
MAX_TODO_CHARS = 200
MAX_CHANGED = 50
MAX_NAME_CHARS = 300
MAX_TOOL_CHARS = 100
ALLOWED_KEYS = frozenset(
    {
        "schema",
        "job_id",
        "attempt",
        "elapsed_seconds",
        "updated",
        "tool_calls",
        "last_tool",
        "todo",
        "commits",
        "changed",
    }
)


def find_transcript(config_dir: Path, session: str) -> Path | None:
    """The session's JSONL under <config_dir>/projects/<one folder per working directory>/. Globbed, so the folder
    name's encoding does not matter. None when it is not there (yet)."""
    try:
        found = sorted((Path(config_dir) / "projects").glob(f"*/{session}.jsonl"))
    except OSError:
        return None
    return found[-1] if found else None


def read_transcript(path: Path) -> tuple[int, str | None, str | None]:
    """(tool calls, the last tool's name, the title of the in-progress to-do). Reads tool_use blocks only and keeps
    nothing from them but the name and, for TodoWrite, the title of the item in progress."""
    calls, last, todo = 0, None, None
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            msg = ev.get("message") if isinstance(ev, dict) else None
            content = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(content, list):
                continue
            for block in content:
                if not (isinstance(block, dict) and block.get("type") == "tool_use"):
                    continue
                name = block.get("name")
                if not isinstance(name, str):
                    continue
                calls += 1
                last = _TOOL_UNSAFE.sub("", name)[:MAX_TOOL_CHARS] or None
                if name == "TodoWrite":
                    todo = _in_progress(block.get("input"))
    return calls, last, todo


def _in_progress(tool_input: object) -> str | None:
    items = tool_input.get("todos") if isinstance(tool_input, dict) else None
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and item.get("status") == "in_progress":
            title = item.get("content")
            if isinstance(title, str):
                # control and format characters (escape sequences, newlines, bidi overrides) never leave the laptop
                clean = "".join(ch for ch in title if unicodedata.category(ch)[0] != "C")
                return clean[:MAX_TODO_CHARS] or None
    return None


def _git_readonly(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    """git that takes no optional locks, so a report can never race the agent's own commit for index.lock."""
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=60,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
    )


def git_facts(cwd: Path, base: str | None) -> tuple[int | None, list[dict]]:
    """(commits on the branch since the base, up to MAX_CHANGED {file, added, removed} against the base)."""
    if not base:
        return None, []
    counted = _git_readonly(cwd, "rev-list", "--count", f"{base}..HEAD")
    commits = (
        int(counted.stdout.strip())
        if counted.returncode == 0 and counted.stdout.strip().isdigit()
        else None
    )
    stat = _git_readonly(
        cwd, "diff-index", "--numstat", base
    )  # unlike `git diff`, it never writes the index
    changed: list[dict] = []
    for row in stat.stdout.splitlines() if stat.returncode == 0 else []:
        parts = row.split("\t", 2)
        if len(parts) != 3:
            continue
        added, removed, name = parts  # binary files show "-"
        changed.append({"file": name[:MAX_NAME_CHARS], "added": int(added) if added.isdigit() else 0,
                        "removed": int(removed) if removed.isdigit() else 0})  # fmt: skip
        if len(changed) >= MAX_CHANGED:
            break
    return commits, changed


def build_progress(
    *, job_id: str, attempt: int, elapsed: float, config_dir: Path, session: str, cwd: Path, base: str | None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> bytes:  # fmt: skip
    calls, last, todo = 0, None, None
    transcript = find_transcript(config_dir, session)
    if transcript is not None:
        try:
            calls, last, todo = read_transcript(transcript)
        except OSError:
            pass  # fail soft: the counts stay empty
    commits, changed = git_facts(cwd, base)
    doc = {
        "schema": PROGRESS_SCHEMA, "job_id": job_id, "attempt": attempt, "elapsed_seconds": int(elapsed),
        "updated": now().strftime("%Y-%m-%dT%H:%M:%SZ"), "tool_calls": calls, "last_tool": last, "todo": todo,
        "commits": commits, "changed": changed,
    }  # fmt: skip
    assert set(doc) == ALLOWED_KEYS
    return json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8")


@contextmanager
def reporting(
    build: Callable[[], bytes],
    send: Callable[[bytes], None] | None,
    interval: float,
    job_id: str,
) -> Iterator[Callable[[], None]]:
    """Run `tick` every `interval` seconds on a daemon thread while the block runs; yields `tick` so a test can call
    it directly. A failure in build or send warns once (the error's type only, never its text) and is skipped."""
    warned = [False]

    def tick() -> None:
        if send is None:
            return
        try:
            send(build())
        except Exception as e:  # noqa: BLE001 - a progress report must never affect the job
            if not warned[0]:
                warned[0] = True
                log.warning("agent progress report failed (%s); skipping reports that fail", type(e).__name__,
                            extra={"job_id": job_id})  # fmt: skip

    stop = threading.Event()

    def loop() -> None:
        while not stop.wait(interval):
            tick()

    thread = threading.Thread(target=loop, name="agent-progress", daemon=True)
    thread.start()
    try:
        yield tick
    finally:
        stop.set()
        thread.join(timeout=5)  # a slow copy in flight must not hold the job's hand-back
