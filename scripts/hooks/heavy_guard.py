#!/usr/bin/env python3
"""Claude Code PreToolUse hook for Bash and PowerShell (ADR 0122): denies a heavy command that does not run through
the gate (scripts/heavy, heavy.ps1, heavy.py). Steps and their patterns come from observability/step-costs.json.

Reads the hook JSON on stdin. Denies by printing the permissionDecision JSON; allows by printing nothing. Exit 0
either way. Fails open: any internal error allows the command and prints one line to stderr. Stdlib only.

Matching is deliberately shallow. It splits the command at && || ; | and newlines (outside quotes), skips cd,
removes wrappers (bash, pwsh -Command, python, env assignments, &) and tests each segment's first program. A borderline
case is allowed rather than blocked (ADR 0122 trade-off: a false match blocks a harmless command)."""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COSTS_FILE = ROOT / "observability" / "step-costs.json"
TOOLS = {"Bash", "PowerShell"}
SHELLS = {"bash", "sh", "zsh", "pwsh", "powershell"}
PYTHONS = {"python", "python3", "py"}
PASSTHROUGH = {"time", "nohup", "command", "exec"}
CD = {"cd", "set-location", "pushd", "sl"}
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


def normalize(seg, depth=0):
    """The segment with wrappers removed; None for cd; a wrapped gate comes back as 'heavy ...'."""
    for _ in range(30):
        seg = seg.strip().lstrip("(&{ ").strip()
        if not seg:
            return None
        tok, _, rest = seg.partition(" ")
        rest = rest.strip()
        name = base(tok)
        if re.match(r"^[A-Za-z_]\w*=", tok) or name in PASSTHROUGH:
            seg = rest
        elif name in CD:
            return None
        elif name in SHELLS or name in PYTHONS:
            seg = rest
            while seg.startswith("-"):
                flag, _, after = seg.partition(" ")
                after = after.strip()
                if name in SHELLS and flag.lower() in COMMAND_FLAGS:
                    inner = after.strip("'\"")
                    return normalize(inner, depth + 1) if depth < 3 else None
                if flag.lower() in FLAGS_WITH_VALUE:
                    after = after.partition(" ")[2].strip()
                seg = after
        else:
            return seg
    return None


def match_step(command, steps):
    """The step name of the first segment that is heavy and not wrapped, else None."""
    for seg in split_segments(command):
        norm = normalize(seg)
        if not norm:
            continue
        if base(norm.split(None, 1)[0]) in GATE:
            continue
        for name, step in steps.items():
            if any(re.search(p, norm) for p in step["patterns"]):
                return name
    return None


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
    step = match_step(command, steps)
    if step:
        deny(step)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001  fail open: a broken guard must not block all Bash
        print(f"heavy_guard: failed open ({type(e).__name__}: {e})", file=sys.stderr)
    sys.exit(0)
