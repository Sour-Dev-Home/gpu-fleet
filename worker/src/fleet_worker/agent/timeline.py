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

# When a chained command has several real runs, the earliest kind in this order names it, so
# `scripts/check.sh && git push` is a check.
_ORDER = ("check", "gate", "build", "test", "gh", "git")
_QUOTED = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'[^']*'")
MAX_COMMAND_CHARS = (
    4096  # bash_kind reads this much of a command: bounds the quote stripper's worst case
)
_SEGMENTS = re.compile(r"&&|\|\||[;|\n]")
_ASSIGN = re.compile(r"[A-Za-z_]\w*=\S*$")
_INTERPRETERS = frozenset({"bash", "sh", "pwsh", "powershell", "python", "python3", "node"})
_CHECK = re.compile(r"(?:^|/)check(?:-full)?\.(?:sh|ps1|py|mjs)$|(?:^|/)scripts/check(?:-full)?$")
_GATE = re.compile(r"(?:^|/)scripts/heavy(?:\.\w+)?$")


def _base(word: str) -> str:
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name.removesuffix(".exe")


def _segment_kind(words: list[str]) -> str | None:
    while words and (_ASSIGN.match(words[0]) or words[0] == "("):
        words = words[1:]
    if words and words[0].startswith("("):
        words = [words[0][1:], *words[1:]]
    if words and _base(words[0]) in _INTERPRETERS:  # `bash scripts/check.sh`, `python -m pytest`
        words = [w for w in words[1:] if not w.startswith("-")]
    if len(words) >= 2 and _base(words[0]) == "uv" and words[1] == "run":
        words = words[2:]
    if not words:
        return None
    head, rest = words[0].replace("\\", "/"), words[1:]
    base = _base(head)
    if _CHECK.search(head):
        return "check"
    if _GATE.search(head):
        return "gate"
    if base == "msbuild" or (base == "dotnet" and rest[:1] == ["build"]):
        return "build"
    if (
        base in ("pytest", "vitest")
        or (base == "dotnet" and rest[:1] == ["test"])
        or (base in ("npm", "npx") and (rest[:1] == ["test"] or rest[:2] == ["run", "test"]))
        or (base == "npx" and rest[:1] in (["vitest"], ["pytest"]))
    ):
        return "test"
    if base in ("gh", "git") and rest:
        return base
    return None


def bash_kind(command: object) -> str:
    """The kind of a Bash command: check, gate, build, test, gh, git or other. Only the kind is kept. Quoted text is
    dropped first (so `bash -c "gh pr view"` is other: it is not unwrapped), the command is split at `&&`, `||`, `;`,
    `|` and newlines, and each segment is named by the program it starts with, not by words elsewhere in it."""
    if not isinstance(command, str):
        return "other"
    kinds = set()
    # The quote stripper is quadratic on an unclosed quote; the programs that name a command come first anyway.
    for seg in _SEGMENTS.split(_QUOTED.sub('""', command[:MAX_COMMAND_CHARS])):
        kind = _segment_kind(seg.split())
        if kind:
            kinds.add(kind)
    return next((k for k in _ORDER if k in kinds), "other")


def tool_kind(name: str, tool_input: object) -> str:
    if name == "Bash":
        return bash_kind(tool_input.get("command") if isinstance(tool_input, dict) else None)
    clean = _TOOL_UNSAFE.sub("", name)[:MAX_TOOL_CHARS] or "unknown"
    if clean.startswith(
        "mcp__"
    ):  # the tool part of an MCP name is the server's own text: keep the server only
        clean = "mcp__" + clean[5:].split("__", 1)[0]
    return clean


def _when(ev: dict) -> float | None:
    """Epoch seconds, or None for a stamp that is missing, has no zone (it would be read as local time), or cannot be
    converted (naive year 1 raises OSError)."""
    raw = ev.get("timestamp")
    if not isinstance(raw, str):
        return None
    try:
        when = datetime.fromisoformat(raw)
        return when.timestamp() if when.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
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


def read_timeline(path: Path, since: float | None = None) -> dict:
    """{model_seconds, tool_seconds, by_kind, slowest} from the session log at `path`. Lines that do not parse are
    skipped, and so are events stamped before `since` (epoch seconds: the job's start; a resumed session's log holds
    the earlier jobs' events too) or with no zone. Model and tool spans can overlap when a tool starts before its
    assistant message ends, so model plus tool seconds can exceed the elapsed time. ValueError when no event carries a
    readable timestamp (an empty or foreign file); OSError if unreadable."""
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
            if (
                at is None
                or kind not in ("assistant", "user")
                or (since is not None and at < since)
            ):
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


def build_timeline(
    config_dir: Path, session: str, overhead: dict, job_id: str, since: float | None = None
) -> dict | None:
    """The hand-back's `timeline`: the log's split (events from `since`, the job's start, on) plus the worker's own
    `overhead` seconds; None, with one warning (the error's type only), when the log is missing, unreadable, not in the
    shape expected, or the overhead is not numeric."""
    try:
        found = find_transcript(config_dir, session)
        if found is None:
            raise FileNotFoundError("no session log")
        doc = read_timeline(found, since)
        doc["overhead"] = {k: round(float(overhead.get(k, 0.0)), 1) for k in sorted(OVERHEAD_KEYS)}
    except Exception as e:  # noqa: BLE001 - the timeline must never affect the job
        log.warning("agent timeline skipped (%s)", type(e).__name__, extra={"job_id": job_id})
        return None
    return doc
