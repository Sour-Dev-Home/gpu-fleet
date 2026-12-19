"""PreToolUse(Bash|PowerShell) guard: the git stash stack is shared by every worktree on the machine, so an agent may
read it (list, show) and restore from it (apply, drop) but never write or pop it. A Python copy of the maintainer's
user-level guard, for the worker's own Claude config. Cases: no_git_stash.cases.json."""

import json
import re
import sys

STASH = re.compile(
    r"(?:^|[;&|(\n])\s*git(?:\s+-(?:c|C)\s+\S+)*\s+stash(?=\s*$|\s*[;&|)\n]|\s+-|\s+(?:push|save|pop|clear)\b)",
    re.MULTILINE,
)


def main() -> None:
    try:
        command = json.loads(sys.stdin.read()).get("tool_input", {}).get("command", "")
    except (ValueError, AttributeError):
        return
    if not isinstance(command, str) or not STASH.search(command):
        return
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": "git stash push/save/pop/clear and bare git stash are blocked (shared stash "
        "stack). Set work aside with a temporary WIP commit; git stash list/show/apply/drop stay allowed.",
    }}))  # fmt: skip


if __name__ == "__main__":
    main()
