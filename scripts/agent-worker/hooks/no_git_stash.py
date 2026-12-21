"""PreToolUse(Bash|PowerShell) guard: the git stash stack is shared by every worktree on the machine, so an agent may
read it (list, show) and restore from it (apply, drop) but never write or pop it. `create` is denied too: on
2026-12-21 a job refused a stash used create, a temporary ref and apply to do the same thing (ADR 0141). A Python
copy of the maintainer's user-level guard, for the worker's own Claude config; setup.ps1 installs it. A call this
hook cannot parse is denied (fail closed). Wrappers (bash -c, pwsh -c) are best-effort and not covered. Cases:
no_git_stash.cases.json."""

import json
import re
import sys

# git's global options before the subcommand: -c/-C with a (quoted) value, --git-dir x, --no-pager, --work-tree=x
GIT_OPTIONS = (
    r"""(?:\s+-[cC]\s+(?:"[^"]*"|'[^']*'|\S+)"""
    r"""|\s+--(?:git-dir|work-tree|namespace)\s+(?:"[^"]*"|'[^']*'|\S+)"""
    r"""|\s+--[\w-]+(?:=(?:"[^"]*"|'[^']*'|\S+))?)*"""
)
# Where a command may start: the line start, a separator or `{`, an unescaped backtick (`git stash create` in
# backticks; an escaped one sits inside a quoted argument), or then/do/else. Then any assignments in front of it:
# FOO=1 or FOO="a b" (shell), `s=` before a backtick, and `$s = ` (PowerShell). Every piece is bounded and starts
# with a distinct character, so nothing backtracks badly.
VALUE = r"""(?:"[^"]*"|'[^']*'|[^\s;&|()"'`]*)"""
START = (
    r"(?:^|[;&|({\n]|(?<!\\)`|\b(?:then|do|else)\b)\s*"
    r"(?:(?:\$?\w+=" + VALUE + r"\s+|\$?\w+=`|\$\w+\s*=\s*))*"
)
SUBCOMMAND = r"""["']?(?:push|save|pop|clear|create|store)\b["']?"""
STASH = re.compile(
    START
    + r"git(?:\.exe)?"
    + GIT_OPTIONS
    + r"\s+stash(?=\s*$|\s*[;&|)\n`]|\s+-|\s+"
    + SUBCOMMAND
    + ")",
    re.MULTILINE,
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
    if not STASH.search(command):
        return  # nothing that writes the stash
    deny(
        "git stash push/save/pop/clear/create/store and bare git stash are blocked (shared stash stack). Set work "
        "aside with a temporary WIP commit. Do not reach the same result another way. git stash "
        "list/show/apply/drop stay allowed."
    )


if __name__ == "__main__":
    main()
