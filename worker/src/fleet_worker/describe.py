"""One shot piece to one prose description: a headless Claude Code call (Sonnet, on the maintainer's
subscription) over dense frames (ADR 0104). Maintainer-side only: the fleet's workers never run this.

Messages of the exceptions hold codes and counts only, never model text."""

import dataclasses
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import dense, limits, pass1
from .loop import JobFailed
from .packaged import load_prompt


def child_env() -> dict[str, str]:
    """The environment for a `claude` call: only the subscription sign-in may be used. Without ANTHROPIC_* (a key or
    another host) and CLAUDE_CODE_USE_* (a cloud account) it cannot be billed or sent elsewhere; the broker's admin
    token never goes either."""
    return {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("ANTHROPIC_", "CLAUDE_CODE_USE_"))
        and k.upper() != "FLEET_ADMIN_TOKEN"
    }


# The version: changing any of these is describe-v2.
VERSION = "describe-v1"
MODEL = "sonnet"
FPS = 4.0
CAP = 16
EDGE = 0.2
MAX_SIDE = 1280
MAX_CHARS = 4000
TIMEOUT = 600

_ARGS = [
    "-p",
    "--model",
    MODEL,
    "--allowedTools",
    "Read",
    "--disallowedTools",
    "Bash,Write,Edit,WebFetch,WebSearch,Task,Agent,Glob,Grep,NotebookEdit",
    "--permission-mode",
    "dontAsk",
    "--strict-mcp-config",
    "--max-turns",
    "40",
    "--output-format",
    "stream-json",
    "--verbose",
]


# Narrow on purpose: a bare "limit" would also match a context-length error and stop every re-run.
_LIMIT = re.compile(
    r"usage limit|session limit|weekly limit|\d+-hour limit|hit your [\w ]{0,30}limit",
    re.IGNORECASE,
)


class DescribeError(Exception):
    pass


class Unread(DescribeError):
    """The model did not open every frame."""


class BadAnswer(DescribeError):
    """No usable answer: an error result, an empty, over-long or looping text."""


class BadClip(DescribeError):
    """The clip could not be probed or cut into frames (a corrupt or missing file)."""


class Limit(DescribeError):
    """The subscription's usage limit stopped the call."""


def looped(text: str, n: int = 5, times: int = 4) -> bool:
    words = text.lower().split()
    seen: dict[tuple[str, ...], int] = {}
    for i in range(len(words) - n + 1):
        key = tuple(words[i : i + n])
        seen[key] = seen.get(key, 0) + 1
        if seen[key] >= times:
            return True
    return False


def _parse(stdout: str) -> tuple[set[str], dict | None]:
    """The frame names whose Read came back without an error (main thread only; a subagent's Reads are not ours),
    and the result event."""
    asked: dict[str, str] = {}  # Read tool_use id -> frame name
    read: set[str] = set()
    result = None
    for line in stdout.split("\n"):  # not splitlines: JSON text may hold U+2028 and the like
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        kind = ev.get("type")
        if kind == "result":
            result = ev
        elif kind in ("assistant", "user") and ev.get("parent_tool_use_id") is None:
            content = (ev.get("message") or {}).get("content") or []
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                if (
                    kind == "assistant"
                    and block.get("type") == "tool_use"
                    and block.get("name") == "Read"
                ):
                    path = str((block.get("input") or {}).get("file_path", ""))
                    asked[str(block.get("id"))] = path.replace("\\", "/").rsplit("/", 1)[-1]
                elif (
                    kind == "user"
                    and block.get("type") == "tool_result"
                    and block.get("is_error") is not True
                    and str(block.get("tool_use_id")) in asked
                ):
                    read.add(asked[str(block["tool_use_id"])])
    return read, result


def describe_piece(clip: Path, sha256: str, run=subprocess.run) -> dict:
    try:
        duration, times = pass1.frame_times(clip)
        idx = dense.pick(times, duration, edge=EDGE, fps=FPS, cap=CAP)
        # Only max_side is read from this config.
        cfg = dataclasses.replace(pass1.VERSIONS["pass1-v2"], max_side=MAX_SIDE)
        frames = pass1.extract_frames(clip, cfg, times=[times[i] for i in idx])
    except JobFailed as e:
        raise BadClip(f"frames: {e.reason}") from None
    exe = "claude"
    if run is subprocess.run:
        # On Windows this resolves the native claude.exe. An npm .cmd shim could leave the node
        # grandchild holding the pipes after a timeout kill.
        found = shutil.which("claude")
        if found is None:
            raise DescribeError("claude is not on PATH")
        exe = found
    with tempfile.TemporaryDirectory() as tmp:
        names = []
        for k, f in enumerate(frames, 1):
            name = f"f{k}_t{f.time:.2f}.jpg"
            (Path(tmp) / name).write_bytes(f.jpeg)
            names.append(name)
        prompt = load_prompt(VERSION).replace("{files}", " ".join(names))
        failure: DescribeError | None = None
        spent: dict[str, int] = {}  # both attempts: a retried call was paid for too
        # Never the metered API (a key here would bill it) and never the broker's admin token.
        env = child_env()
        for _attempt in range(2):
            try:
                proc = run(
                    [exe, *_ARGS],
                    cwd=tmp,
                    input=prompt,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",  # Claude's stream is UTF-8, not the locale's codec
                    errors="replace",
                    env=env,
                    timeout=TIMEOUT,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                raise BadAnswer("timeout") from None
            read, result = _parse(proc.stdout or "")
            limits.report(
                proc.stdout or ""
            )  # the subscription's 5-hour and weekly readings (ADR 0111)
            for k, v in ((result or {}).get("usage") or {}).items():
                if k.endswith("_tokens") and isinstance(v, int):
                    spent[k] = spent.get(k, 0) + v
            got = sum(1 for n in names if n in read)
            bad = result is None or result.get("is_error") or result.get("subtype") != "success"
            if bad or got == 0:
                # The usage limit (never echoed) may come as a normal result or only on stderr.
                said = f"{(result or {}).get('result', '')}\n{proc.stderr or ''}"
                if _LIMIT.search(said):
                    raise Limit("usage limit")
            if bad:
                raise BadAnswer("no result" if result is None else "error result")
            if got < len(names):
                failure = Unread(f"read {got} of {len(names)} frames")
                continue
            text = str(result.get("result", "")).strip()
            if not text or len(text) > MAX_CHARS or looped(text):
                failure = BadAnswer("empty, over-long or looping answer")
                continue
            return {
                "version": VERSION,
                "model": MODEL,
                "input_sha256": sha256,
                "frame_times": [f.time for f in frames],
                "text": text,
                "usage": {**(result.get("usage") or {}), **spent},
            }
        assert failure is not None
        raise failure
