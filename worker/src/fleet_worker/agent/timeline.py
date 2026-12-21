"""Where an agent job's time went (ADR 0139): read the job's Claude session log and keep only seconds, counts and kind
names. Model time is the wait for the model between a prompt or a tool result and the end of its reply. Tool time is
each call's span from its tool_use to its tool_result, matched by id; the wall-clock split counts overlapping calls
once. Never a command, path, file content, tool input or output, or model text: a Bash command is looked at only to
choose a kind from a fixed set, and every other tool is named by its sanitized tool name. A missing, unreadable or
unexpected log gives None and one warning: it never touches the job."""

import json
import logging
import re
from datetime import datetime
from pathlib import Path

from fleet_worker.agent.progress import _TOOL_UNSAFE, MAX_TOOL_CHARS, find_transcript

log = logging.getLogger(__name__)

TIMELINE_KEYS = frozenset({"model_seconds", "tool_seconds", "by_kind", "slowest", "overhead"})
OVERHEAD_KEYS = frozenset({"to_first_claude_seconds", "checks_seconds"})
SLOWEST = 10

# first match wins, in this order, so `scripts/check.sh && git push` is a check
_BASH_KINDS = (
    (
        "check",
        re.compile(r"scripts[/\\]check\b|check-full|(?:^|[\s/\\])check\.(?:sh|ps1|py|mjs)\b"),
    ),
    ("gate", re.compile(r"scripts[/\\]heavy\b")),
    ("build", re.compile(r"\bdotnet\s+build\b|\bmsbuild\b", re.IGNORECASE)),
    (
        "test",
        re.compile(r"\bdotnet\s+test\b|\bpytest\b|\b(?:npm|npx)\s+(?:run\s+)?test\b|\bvitest\b"),
    ),
    ("gh", re.compile(r"(?:^|[\s;&|(])gh\s")),
    ("git", re.compile(r"(?:^|[\s;&|(])git\s")),
)


def bash_kind(command: object) -> str:
    """The kind of a Bash command: check, gate, build, test, gh, git or other. Only the kind is kept."""
    if isinstance(command, str):
        for kind, pattern in _BASH_KINDS:
            if pattern.search(command):
                return kind
    return "other"


def tool_kind(name: str, tool_input: object) -> str:
    if name == "Bash":
        return bash_kind(tool_input.get("command") if isinstance(tool_input, dict) else None)
    return _TOOL_UNSAFE.sub("", name)[:MAX_TOOL_CHARS] or "unknown"


def _when(ev: dict) -> float | None:
    raw = ev.get("timestamp")
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return None


def _union(spans: list[tuple[float, float]]) -> float:
    total, end = 0.0, None
    for a, b in sorted(spans):
        if end is None or a > end:
            total += b - a
            end = b
        elif b > end:
            total += b - end
            end = b
    return total


def read_timeline(path: Path) -> dict:
    """{model_seconds, tool_seconds, by_kind, slowest} from the session log at `path`. Lines that do not parse are
    skipped. ValueError when no event carries a readable timestamp (an empty or foreign file); OSError if unreadable."""
    model, anchor, last_reply = 0.0, None, None
    open_calls: dict[str, tuple[str, float]] = {}  # tool_use id -> (kind, start)
    calls: list[tuple[str, float, float]] = []  # (kind, start, end)
    seen = 0

    def flush() -> float:
        return (
            max(0.0, last_reply - anchor) if anchor is not None and last_reply is not None else 0.0
        )

    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                ev = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(ev, dict) or ev.get("isSidechain") is True:
                continue
            kind, at = ev.get("type"), _when(ev)
            if at is None or kind not in ("assistant", "user"):
                continue
            seen += 1
            msg = ev.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            blocks = (
                [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
            )
            if kind == "assistant":
                last_reply = at
                for b in blocks:
                    if (
                        b.get("type") == "tool_use"
                        and isinstance(b.get("id"), str)
                        and isinstance(b.get("name"), str)
                    ):
                        open_calls[b["id"]] = (tool_kind(b["name"], b.get("input")), at)
            else:
                model += flush()
                anchor, last_reply = at, None
                for b in blocks:
                    started = (
                        open_calls.pop(b["tool_use_id"], None)
                        if b.get("type") == "tool_result" and isinstance(b.get("tool_use_id"), str)
                        else None
                    )
                    if started is not None:
                        calls.append((started[0], started[1], max(at, started[1])))
    if not seen:
        raise ValueError("no timestamped events")
    model += flush()
    by_kind: dict[str, dict] = {}
    for k, a, b in calls:
        row = by_kind.setdefault(k, {"calls": 0, "seconds": 0.0})
        row["calls"] += 1
        row["seconds"] += b - a
    for row in by_kind.values():
        row["seconds"] = round(row["seconds"], 1)
    slowest = sorted(calls, key=lambda c: c[1] - c[2])[:SLOWEST]
    return {
        "model_seconds": round(model, 1),
        "tool_seconds": round(_union([(a, b) for _, a, b in calls]), 1),
        "by_kind": dict(sorted(by_kind.items(), key=lambda kv: -kv[1]["seconds"])),
        "slowest": [{"kind": k, "seconds": round(b - a, 1)} for k, a, b in slowest],
    }


def build_timeline(config_dir: Path, session: str, overhead: dict, job_id: str) -> dict | None:
    """The hand-back's `timeline`: the log's split plus the worker's own `overhead` seconds; None, with one warning
    (the error's type only), when the log is missing, unreadable or not in the shape expected."""
    try:
        found = find_transcript(config_dir, session)
        if found is None:
            raise FileNotFoundError("no session log")
        doc = read_timeline(found)
    except Exception as e:  # noqa: BLE001 - the timeline must never affect the job
        log.warning("agent timeline skipped (%s)", type(e).__name__, extra={"job_id": job_id})
        return None
    doc["overhead"] = {k: round(float(overhead[k]), 1) for k in sorted(OVERHEAD_KEYS)}
    return doc
