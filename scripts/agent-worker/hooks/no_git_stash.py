"""PreToolUse(Bash|PowerShell) guard: the git stash stack is shared by every worktree on the machine, so an agent may
read it (list, show) and restore from it (apply, drop) but never write or pop it. `create` is denied too: on
2026-12-21 a job refused a stash used create, a temporary ref and apply to do the same thing (ADR 0141). A Python
copy of the maintainer's user-level guard, for the worker's own Claude config; setup.ps1 installs it. A call this
hook cannot parse is denied (fail closed). Wrappers (bash -c, pwsh -c) are best-effort and not covered. Cases:
no_git_stash.cases.json.

How it reads a command: one pass over the text (no regex over the whole command, no recursion) cuts it into command
segments and words; each segment is then checked on its own. Single quotes, comments, heredoc bodies and PowerShell
here-strings are text; inside double quotes only `$(` and (Bash) a backtick start a command."""

import json
import re
import sys

WRITES = {"push", "save", "pop", "clear", "create", "store"}
SKIP_WORDS = {"then", "do", "else", "elif", "if", "while", "until", "!", "time"}
OPTION_WITH_VALUE = {"-c", "-C", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix", "--config-env"}  # fmt: skip
ENV_ASSIGN = re.compile(r"[A-Za-z_]\w*\+?=")  # FOO=1
PS_ASSIGN = re.compile(r"(?:\[[\w.]+\])*\$[\w:.]+\+?=(.*)", re.DOTALL)  # [string]$s=x, $env:A=x
PS_VARIABLE = re.compile(r"(?:\[[\w.]+\])*\$[\w:.]+")  # `$s` of `$s = x`
REDIRECT = re.compile(r"(?:\d*|\*)[<>]|&>")
HEREDOC = re.compile(
    r"<<-?[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|\\?([A-Za-z_][\w.-]*))"
)  # the body is text, quoted tag or not (a `$(...)` in an unquoted body is not looked at); a letter, so not 1<<2


def writes_stash_in(words: list[str]) -> bool:
    """Is this one command segment (unquoted words) a git stash that writes?"""
    k = 0
    while k < len(words):  # skip what may stand in front of the command
        word = words[k]
        if (
            PS_VARIABLE.fullmatch(word)
            and k + 1 < len(words)
            and words[k + 1].startswith(("=", "+="))
        ):
            word += words[k + 1]  # `$s = x`: glue the two words
            k += 1
        found = PS_ASSIGN.fullmatch(word)
        if found and found[1]:
            words[k] = found[1]  # `$s=git stash`: the command starts right after the =
            break
        if found or ENV_ASSIGN.match(word) or word.lower() in SKIP_WORDS:
            k += 1
        else:
            break
    if k >= len(words) or words[k].lower().replace("\\", "/").rsplit("/", 1)[-1] not in (
        "git",
        "git.exe",
    ):
        return False
    k += 1
    while k < len(words) and words[k].startswith("-"):  # git's global options
        k += 2 if words[k] in OPTION_WITH_VALUE else 1
    if k >= len(words) or words[k] != "stash":
        return False
    sub = words[k + 1] if k + 1 < len(words) else ""
    return sub == "" or sub.startswith("-") or sub in WRITES or bool(REDIRECT.match(sub))


def close(words: list[str], word: list[str]) -> bool:
    """End the current word and segment; True if the segment is a stash that writes."""
    if word:
        words.append("".join(word))
        word.clear()
    hit = bool(words) and writes_stash_in(words)
    words.clear()
    return hit


def writes_stash(text: str, tool: str = "") -> bool:
    powershell = tool == "PowerShell"
    escape = "`" if powershell else "\\"
    # frames: (kind, words of the segment, current word); a "dq" frame shares the lists of the frame below it
    stack = [("cmd", [], [])]
    heredoc, i, n = None, 0, len(text)
    while i < n:
        kind, words, word = stack[-1]
        c = text[i]
        i += 1
        if (
            c == escape and i < n
        ):  # an escaped character is literal (a backslash-newline joins lines)
            if text[i] != "\n":
                word.append(text[i])
            i += 1
        elif kind == "dq":
            if c == '"':
                stack.pop()
            elif c == "$" and text.startswith("(", i):
                i += 1
                stack.append(("sub", [], []))
            elif c == "`" and not powershell:
                stack.append(("bt", [], []))
            else:
                word.append(c)
        elif c == "'" or (
            powershell and c == "@" and text.startswith("'", i)
        ):  # literal up to the closing quote
            end = text.find("\n'@" if c == "@" else "'", i)
            word.append(text[i : end if end >= 0 else n])
            i = n if end < 0 else end + (3 if c == "@" else 1)
        elif (
            c == "#" and not word
        ):  # a comment, to the end of the line: its apostrophes open nothing
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif c == '"':
            word.append("")
            stack.append(("dq", words, word))
        elif c == "$" and text.startswith("(", i):
            i += 1
            word.append("")  # its output is (part of) a word here: `-C $(pwd)`
            stack.append(("sub", [], []))
        elif c == "$" and text.startswith("{", i):  # ${VAR}: its braces end no command
            end = text.find("}", i)
            end = n if end < 0 else end + 1
            word.append(text[i - 1 : end])
            i = end
        elif c == "`":  # Bash backtick: opens a command, or closes the one that is open
            if kind != "bt":
                word.append("")
                stack.append(("bt", [], []))
            elif close(words, word):
                return True
            else:
                stack.pop()
        elif (
            c == "<"
            and not powershell
            and (found := HEREDOC.match(text, i - 1))
            and text[i - 2 : i - 1] != "<"
        ):
            heredoc = found[1] or found[2] or found[3]
            i = found.end()
        elif c in " \t\r":
            if word:
                words.append("".join(word))
                word.clear()
        elif c in ";|(){}\n" or (
            c == "&" and text[i - 2 : i - 1] not in ("<", ">")
        ):  # not the & of 2>&1
            if close(words, word):
                return True
            if c == ")" and kind == "sub":
                stack.pop()
            elif (
                c == "\n" and heredoc is not None
            ):  # skip the literal body, up to the line that is the tag
                while i < n:
                    end = text.find("\n", i)
                    end = n if end < 0 else end
                    done = text[i:end].strip() == heredoc
                    i = end if done else end + 1
                    if done:
                        break
                heredoc = None
        else:
            word.append(c)
    return any(
        close(words, word) for kind, words, word in reversed(stack) if kind != "dq"
    )  # unbalanced input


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
    try:
        hit = writes_stash(command, str(payload.get("tool_name")))
    except Exception as e:  # noqa: BLE001 - a crash here could let the call through
        return deny(f"hook could not read the command ({type(e).__name__})")
    if not hit:
        return  # nothing that writes the stash
    deny(
        "git stash push/save/pop/clear/create/store and bare git stash are blocked (shared stash stack). Set work "
        "aside with a temporary WIP commit. Do not reach the same result another way. git stash "
        "list/show/apply/drop stay allowed."
    )


if __name__ == "__main__":
    main()
