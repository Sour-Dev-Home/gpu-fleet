#!/usr/bin/env python3
"""Claude Code PreToolUse hook for Bash and PowerShell (ADR 0122): denies a heavy command that does not run through
the gate (scripts/heavy, heavy.ps1, heavy.py). Steps and their patterns come from observability/step-costs.json.

Reads the hook JSON on stdin. Denies by printing the permissionDecision JSON; allows by printing nothing. Exit 0
either way. Fails open: any internal error allows the command and prints one line to stderr. Stdlib only.

Matching is deliberately shallow. It splits the command at && || ; | and newlines (outside quotes), skips cd,
removes wrappers (bash -c '...' is matched again as a whole command; pwsh -Command, python, env, timeout, env
assignments, &, ( { ) } and then/do/else) and tests each segment's first program. A heredoc body is not scanned.
A borderline case is allowed rather than blocked (ADR 0122 trade-off: a false match blocks a harmless command)."""

import json
import re
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COSTS_FILE = ROOT / "observability" / "step-costs.json"
TOOLS = {"Bash", "PowerShell"}
SHELLS = {"bash", "sh", "zsh", "pwsh", "powershell"}
PYTHONS = {"python", "python3", "py"}
PASSTHROUGH = {"time", "nohup", "command", "exec"}  # env and timeout have their own handling
TIMEOUT_VALUE_FLAGS = {"-k", "-s", "--kill-after", "--signal"}
KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "!"}
CD = {"cd", "set-location", "push-location", "pushd", "sl"}
GATE = {"heavy", "heavy.ps1", "heavy.py"}
FLAGS_WITH_VALUE = {"-executionpolicy", "-ep", "-workingdirectory", "-wd"}
COMMAND_FLAGS = {"-c", "-lc", "-command", "-cm"}


def split_segments(cmd):
    """Segments split at && || ; | newline outside quotes. A heredoc ends the scan: its body is text."""
    segs, cur, quote, i = [], [], None, 0
    while i < len(cmd):
        c = cmd[i]
        if quote:
            cur.append(c)
            if c == quote:
                quote = None
        elif c in "'\"":
            quote = c
            cur.append(c)
        elif cmd.startswith("<<", i) and not cmd.startswith("<<<", i):
            nl = cmd.find("\n", i)
            cur.append(cmd[i:nl] if nl >= 0 else cmd[i:])
            break
        elif c in ";|&\n" and (c != "&" or cmd.startswith("&&", i)):
            segs.append("".join(cur))
            cur = []
            i += 2 if cmd.startswith(("&&", "||"), i) else 1
            continue
        else:
            cur.append(c)
        i += 1
    segs.append("".join(cur))
    return [s.strip() for s in segs if s.strip()]


def base(tok):
    name = re.split(r"[\\/]", tok.strip("'\""))[-1].lower()
    return name.removesuffix(".exe")


def tokens_of(seg):
    """Words with quotes kept together (a quoted path with spaces is one word); a broken quote falls back to split()."""
    try:
        return shlex.split(seg, posix=False)
    except ValueError:
        return seg.split()


def unquote(text):
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return text[1:-1]
    return text


def strip_groups(toks):
    """Drops leading ( { & and shell keywords (then, do, else, ...), and trailing ) }, from a segment's words."""
    toks = list(toks)
    while toks:
        head = toks[0].lstrip("({")
        if head != toks[0]:
            toks[0] = head
        if not toks[0] or toks[0] == "&" or toks[0].lower() in KEYWORDS:
            toks.pop(0)
            continue
        break
    while toks and toks[-1].rstrip(")}") != toks[-1]:
        toks[-1] = toks[-1].rstrip(")}")
        if not toks[-1]:
            toks.pop()
    return toks


def unwrap(toks, steps, depth):
    """(rest, step): the words of the program the segment runs, wrappers removed; or a step name found inside a
    `bash -c '...'` string; or (None, None) for cd and empty segments."""
    for _ in range(40):
        toks = strip_groups(toks)
        if not toks:
            return None, None
        name = base(toks[0])
        if re.match(r"^[A-Za-z_]\w*=", toks[0]) or name in PASSTHROUGH:
            toks = toks[1:]
        elif name == "env":
            toks = toks[1:]
            while toks and (toks[0].startswith("-") or re.match(r"^[A-Za-z_]\w*=", toks[0])):
                toks = toks[1:]
        elif name == "timeout":
            toks = toks[1:]
            while toks and toks[0].startswith("-"):
                toks = toks[2:] if toks[0] in TIMEOUT_VALUE_FLAGS else toks[1:]
            if toks and re.match(r"^[\d.]+[smhd]?$", toks[0]):
                toks = toks[1:]
        elif name in CD:
            return None, None
        elif name in SHELLS or name in PYTHONS:
            toks = toks[1:]
            while toks and toks[0].startswith("-"):
                flag = toks[0].lower()
                if name in SHELLS and flag in COMMAND_FLAGS:
                    inner = unquote(" ".join(toks[1:]))
                    return None, match_step(inner, steps, depth + 1) if depth < 3 else None
                toks = toks[2:] if flag in FLAGS_WITH_VALUE else toks[1:]
        else:
            return toks, None
    return None, None


def match_step(command, steps, depth=0):
    """The step names matching the first segment that is heavy and not wrapped (several when two repos share a
    command, like check.sh), else None."""
    for seg in split_segments(command):
        rest, found = unwrap(tokens_of(seg), steps, depth)
        if found:
            return found
        if not rest or base(rest[0]) in GATE:
            continue
        # The program by its file name, so a quoted path with spaces still meets the patterns.
        norm = " ".join([re.split(r"[\\/]", unquote(rest[0]))[-1], *rest[1:]])
        names = [
            n
            for n, st in steps.items()
            if any(re.search(p, norm, re.IGNORECASE) for p in st["patterns"])
        ]
        if names:
            return names
    return None


CD_PREFIX = re.compile(
    r"""^\s*(?:cd|set-location|push-location|pushd)\s+(?:-(?:path|literalpath)\s+)?("[^"]+"|'[^']+'|[^\s;&|]+)\s*(?:&&|;)""",
    re.IGNORECASE,
)


SECOND_CD = re.compile(
    r"(?:^|[;&|(])\s*(?:cd|set-location|push-location|pushd|sl)\b", re.IGNORECASE
)


def repo_root(cwd, command):
    """The nearest directory holding .git (folder or file) from the hook's cwd, moved first by a leading
    `cd <dir> &&`. None when unknown."""
    if not isinstance(cwd, str) or not cwd:
        return None
    start = Path(cwd)
    m = CD_PREFIX.match(command)
    if m:
        target = unquote(m.group(1))
        if target == "-" or any(c in target for c in "$~`"):
            return None  # the shell would expand it to somewhere we cannot know
        if target.startswith(("\\\\", "//")):
            return None  # UNC: never touch the filesystem, an unreachable host can hang
        if SECOND_CD.search(command[m.end() :]):
            return None  # a later cd moves again
        target = re.sub(r"^/([A-Za-z])/", r"\1:/", target)  # Git Bash /c/x -> c:/x
        start = start / target  # an absolute target replaces the base
        if not start.is_dir():
            return None
    start = start.resolve()
    for d in (start, *start.parents):
        if (d / ".git").exists():
            return d
    return None


def pick_step(names, steps, cwd, command):
    """One step from the matches. Two or more: the one whose repo_marker exists at the repo root; when that cannot
    be told, the most expensive (the safe suggestion)."""
    if len(names) == 1:
        return names[0]
    try:
        root = repo_root(cwd, command)
        if root:
            for n in names:
                marker = steps[n].get("repo_marker")
                if marker and (root / marker).exists():
                    return n
    except Exception as e:  # noqa: BLE001  the lookup must never block; fall back to the safe choice
        print(f"heavy_guard: repo lookup failed ({type(e).__name__}: {e})", file=sys.stderr)
    return max(names, key=lambda n: steps[n]["cost_mb"])


def deny(step):
    gate = (ROOT / "scripts" / "heavy").as_posix()
    reason = (
        f"This is a heavy step ('{step}', ADR 0122) and must wait for free memory. Run it through the gate: "
        f"{gate} {step} -- <the same command>   (PowerShell: {gate}.ps1 {step} -- <command>). "
        "A wait can outlive a tool call's 2-minute timeout, so run it in the background."
    )
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        )
    )


def main():
    data = json.load(sys.stdin)
    if data.get("tool_name") not in TOOLS:
        return
    command = data["tool_input"]["command"]
    if not isinstance(command, str):
        raise TypeError("tool_input.command is not a string")
    steps = json.loads(COSTS_FILE.read_text(encoding="utf-8"))["steps"]
    names = match_step(command, steps)
    if names:
        deny(pick_step(names, steps, data.get("cwd"), command))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001  fail open: a broken guard must not block all Bash
        print(f"heavy_guard: failed open ({type(e).__name__}: {e})", file=sys.stderr)
    sys.exit(0)
