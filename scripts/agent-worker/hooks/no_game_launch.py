"""PreToolUse(Bash|PowerShell) guard for fleet agent jobs (ADR 0117): a headless agent must never start the game.
Reading, hashing or listing the exe stays allowed; only a launch at a command position, through a launcher
(Start-Process, start, Invoke-Item, explorer), through `cmd /c`, or by its Steam id is denied. Other wrappers (bash -c,
pwsh -c, Invoke-Expression, a script that launches it) are best-effort and NOT covered. A call this hook cannot
parse is denied (fail closed). Cases: no_game_launch.cases.json."""

import json
import re
import sys

EXE = r"""(?:"[^"\n]*metaphor\.exe"|'[^'\n]*metaphor\.exe'|(?:[^\s;&|"']*[\\/])?metaphor\.exe)"""
AT_COMMAND = r"(?:^|[;&|(\n{])\s*"
LAUNCH = re.compile(
    AT_COMMAND
    + r"(?:cmd(?:\.exe)?\s+/c\s+)?(?:&\s*|\.\s+)?"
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


def deny(reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}))  # fmt: skip


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read())
    except ValueError:
        payload = None
    if not isinstance(
        payload, dict
    ):  # fail closed: a guard that cannot read the call must not wave it through
        return deny("hook could not read the tool call")
    if "tool_input" not in payload:
        return  # no tool input at all: nothing to check
    tool_input = payload["tool_input"]
    if not isinstance(tool_input, dict):
        return deny("hook could not read the tool call (tool_input is not an object)")
    if "command" not in tool_input:
        return  # not a shell command (another tool)
    command = tool_input["command"]
    if not isinstance(command, str):
        return deny("hook could not read the tool call (command is not a string)")
    if not LAUNCH.search(command):
        return  # nothing that launches the game
    deny(
        "Starting the game is blocked on a fleet worker (ADR 0117): runs that need the game belong to the "
        "desktop. Reading or hashing the exe is fine; list this in denied_calls."
    )


if __name__ == "__main__":
    main()
