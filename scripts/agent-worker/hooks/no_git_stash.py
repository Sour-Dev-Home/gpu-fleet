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
STASH = re.compile(
    r"(?:^|[;&|(\n])\s*git"
    + GIT_OPTIONS
    + r"\s+stash(?=\s*$|\s*[;&|)\n]|\s+-|\s+(?:push|save|pop|clear|create|store)\b)",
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
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or not STASH.search(command):
        return  # no shell command (another tool), or nothing that writes the stash
    deny(
        "git stash push/save/pop/clear/create/store and bare git stash are blocked (shared stash stack). Set work "
        "aside with a temporary WIP commit. Do not reach the same result another way. git stash "
        "list/show/apply/drop stay allowed."
    )


if __name__ == "__main__":
    main()
