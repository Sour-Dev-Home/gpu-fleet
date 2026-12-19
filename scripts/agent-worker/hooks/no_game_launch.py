"""PreToolUse(Bash|PowerShell) guard for fleet agent jobs (ADR 0117): a headless agent must never start the game.
Reading, hashing or listing the exe stays allowed; only a launch at a command position, through a launcher
(Start-Process, start, Invoke-Item, explorer) or by its Steam id is denied. Cases: no_game_launch.cases.json."""

import json
import re
import sys

EXE = r"""(?:"[^"\n]*metaphor\.exe"|'[^'\n]*metaphor\.exe'|(?:[^\s;&|"']*[\\/])?metaphor\.exe)"""
AT_COMMAND = r"(?:^|[;&|(\n{])\s*"
LAUNCH = re.compile(
    AT_COMMAND
    + r"(?:&\s*|\.\s+)?"
    + EXE
    + r"""(?=["']?(?:\s|$|[;&|)}]))"""
    + r"|"
    + AT_COMMAND
    + r"(?:cmd(?:\.exe)?\s+/c\s+)?(?:start-process|saps|start|invoke-item|ii|explorer(?:\.exe)?)\b"
    + r"[^;&|\n]*?"
    + EXE
    + r"|steam://(?:rungameid|run)/2679460\b",
    re.IGNORECASE | re.MULTILINE,
)


def main() -> None:
    try:
        command = json.loads(sys.stdin.read()).get("tool_input", {}).get("command", "")
    except (ValueError, AttributeError):
        return
    if not isinstance(command, str) or not LAUNCH.search(command):
        return
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": "Starting the game is blocked on a fleet worker (ADR 0117): runs that need the "
        "game belong to the desktop. Reading or hashing the exe is fine; list this in denied_calls.",
    }}))  # fmt: skip


if __name__ == "__main__":
    main()
