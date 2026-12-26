"""A stand-in for `claude -p` in the agent runner's tests. Acts out FAKE_CLAUDE_MODE:

  ok               commit a file, write .stamp, answer success
  denied-call      as ok, plus a permission denial in the result and in denied_calls
  no-stamp         as ok but never writes .stamp
  stamp-on-resume  writes .stamp only when resumed (--resume)
  usage-limit      an error result naming the usage limit, exit 1
  usage-limit-once as usage-limit when started with --session-id; as ok when resumed (--resume)
  crash            exit 3, nothing on stdout
  hang             sleep for 10 minutes
  commit-then-hang commit a file, leave notes.md uncommitted, write FAKE_CLAUDE_MARKER, sleep 10 minutes (ADR 0142)
  commit-detached-then-hang  as commit-then-hang, then detach HEAD and commit once more there

With FAKE_CLAUDE_RECORD set, appends one JSON line per call: args, stdin, cwd, CLAUDE_CONFIG_DIR and the names of any
FLEET_* variables it can see."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

args = sys.argv[1:]
prompt = sys.stdin.read()
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
record = os.environ.get("FAKE_CLAUDE_RECORD")
if record:
    with open(record, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "args": args, "stdin": prompt, "cwd": os.getcwd(), "config_dir": os.environ.get("CLAUDE_CONFIG_DIR"),
            "fleet_env": sorted(k for k in os.environ if k.upper().startswith("FLEET_")),
        }) + "\n")  # fmt: skip


def flag(name):
    return args[args.index(name) + 1] if name in args else None


session = flag("--session-id") or flag("--resume")
resumed = "--resume" in args
if mode == "crash":
    sys.exit(3)
if mode == "hang":
    if os.environ.get("FAKE_CLAUDE_MARKER"):
        Path(os.environ["FAKE_CLAUDE_MARKER"]).write_text("hanging\n", encoding="utf-8")
    time.sleep(600)
    sys.exit(0)
if (
    mode == "decision-on-resume"
):  # no stamp at first, then a decision when the checks resume the session
    mode = "decision" if resumed else "no-stamp"
if mode == "usage-limit-once":
    mode = "ok" if resumed else "usage-limit"
if mode == "usage-limit":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                      "result": "Claude AI usage limit reached", "session_id": session}))  # fmt: skip
    sys.exit(1)
if os.environ.get(
    "FAKE_CLAUDE_TRANSCRIPT"
):  # ADR 0139: a hand-made session log, timestamps and all
    folder = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / "some-encoded-cwd"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{session}.jsonl").write_text(
        Path(os.environ["FAKE_CLAUDE_TRANSCRIPT"]).read_text(encoding="utf-8"), encoding="utf-8"
    )
if mode == "slow":
    # a transcript the way Claude Code keeps one, with a secret in a tool input, then a pause for the progress reports
    folder = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / "some-encoded-cwd"
    folder.mkdir(parents=True, exist_ok=True)
    tool = lambda name, inp: {
        "type": "assistant",
        "message": {"content": [{"type": "tool_use", "name": name, "input": inp}]},
    }
    lines = [tool("Bash", {"command": "echo SECRET-MARKER"}),
             tool("TodoWrite", {"todos": [{"content": "wire the thing", "status": "in_progress", "activeForm": "x"}]}),
             tool("Edit", {"new_string": "SECRET-MARKER"})]  # fmt: skip
    (folder / f"{session}.jsonl").write_text(
        "\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8"
    )
    time.sleep(float(os.environ.get("FAKE_CLAUDE_SLEEP", "1")))
    mode = "ok"


def commit_then_remove():
    """An agent that commits a seed in one commit and removes it in the next: the history still carries it."""
    seed = os.environ.get("FAKE_CLAUDE_ADD_THEN_REMOVE")
    if seed:
        subprocess.run(["git", "add", "-f", seed], check=True)
        subprocess.run(["git", "commit", "-q", "-m", "oops"], check=True)
        subprocess.run(["git", "rm", "-q", "--cached", seed], check=True)
        subprocess.run(["git", "commit", "-q", "-m", "remove it again"], check=True)


n = len(list(Path(".").glob("agent-*.txt")))
Path(f"agent-{n}.txt").write_text("work\n", encoding="utf-8")
if mode in ("commit-then-hang", "commit-detached-then-hang"):
    # ADR 0142: one commit, one uncommitted file, then work that outlasts the time limit. FAKE_CLAUDE_MARKER is
    # written once the commit is made, so a test can end the time limit at that point and not by a guess.
    # The detached mode then moves HEAD off the branch and commits once more there (with the forced file, if any).
    subprocess.run(["git", "add", f"agent-{n}.txt"], check=True)
    if mode == "commit-then-hang" and os.environ.get("FAKE_CLAUDE_FORCE_ADD"):
        subprocess.run(["git", "add", "-f", os.environ["FAKE_CLAUDE_FORCE_ADD"]], check=True)
    subprocess.run(["git", "commit", "-q", "-m", "wip: fake agent work"], check=True)
    if mode == "commit-detached-then-hang":
        subprocess.run(["git", "checkout", "-q", "--detach"], check=True)
        Path("detached.txt").write_text("elsewhere\n", encoding="utf-8")
        subprocess.run(["git", "add", "detached.txt"], check=True)
        if os.environ.get("FAKE_CLAUDE_FORCE_ADD"):
            subprocess.run(["git", "add", "-f", os.environ["FAKE_CLAUDE_FORCE_ADD"]], check=True)
        subprocess.run(["git", "commit", "-q", "-m", "wip: on a detached HEAD"], check=True)
    Path("notes.md").write_text("found something\n", encoding="utf-8")
    if os.environ.get("FAKE_CLAUDE_MARKER"):
        Path(os.environ["FAKE_CLAUDE_MARKER"]).write_text("committed\n", encoding="utf-8")
    time.sleep(600)
    sys.exit(0)
if mode in ("decision", "bad-decision"):
    # the agent commits one file and leaves another uncommitted, then stops to ask
    subprocess.run(["git", "add", f"agent-{n}.txt"], check=True)
    if os.environ.get("FAKE_CLAUDE_FORCE_ADD"):
        subprocess.run(["git", "add", "-f", os.environ["FAKE_CLAUDE_FORCE_ADD"]], check=True)
    subprocess.run(["git", "commit", "-q", "-m", "wip: fake agent work"], check=True)
    commit_then_remove()
    if os.environ.get(
        "FAKE_CLAUDE_DROP_IGNORE"
    ):  # leaves .gitignore edited, uncommitted: the seed's line is gone
        Path(".gitignore").write_text("# nothing ignored\n", encoding="utf-8")
    Path("notes.md").write_text("found something\n", encoding="utf-8")
    hook = os.environ.get(
        "FAKE_CLAUDE_HOOK"
    )  # a pre-commit hook the worker's commit will meet (core.hooksPath)
    if hook:
        Path("githooks").mkdir(exist_ok=True)
        mark = os.environ.get("FAKE_CLAUDE_HOOK_MARK", "")
        body = (
            "exit 1" if hook == "reject" else f'[ -e "{mark}" ] && exit 0\ntouch "{mark}"\nexit 1'
        )
        Path("githooks/pre-commit").write_text(
            f"#!/bin/sh\n{body}\n", encoding="utf-8", newline="\n"
        )
        Path("githooks/pre-commit").chmod(0o755)  # git on Linux skips a hook that is not executable
    decision = {"question": "Use the cheap or the exact method?", "options": ["cheap", "exact"],
                "recommendation": "exact", "context": "exact costs two more hours"}  # fmt: skip
    if mode == "bad-decision":
        decision["options"] = []
    print(json.dumps({
        "type": "result", "subtype": "success", "is_error": False, "result": "asking", "session_id": session,
        "structured_output": {"check": {"passed": False, "summary": "not run"}, "denied_calls": [],
                              "report": "stopped to ask", "decision": decision},
        "permission_denials": [],
    }))  # fmt: skip
    sys.exit(0)
if mode in ("ok", "denied-call", "check-failed") or (mode == "stamp-on-resume" and resumed):
    Path(".stamp").write_text("stamped\n", encoding="utf-8")
subprocess.run(["git", "add", "-A"], check=True)
if os.environ.get("FAKE_CLAUDE_FORCE_ADD"):  # an agent that commits a git-ignored file (ADR 0140)
    subprocess.run(["git", "add", "-f", os.environ["FAKE_CLAUDE_FORCE_ADD"]], check=True)
subprocess.run(["git", "commit", "-q", "-m", "feat: fake agent work"], check=True)
commit_then_remove()
denied = mode == "denied-call"
print(json.dumps({
    "type": "result", "subtype": "success", "is_error": False, "result": "done", "session_id": session,
    "structured_output": {
        "check": {"passed": mode != "check-failed", "summary": "all green" if mode != "check-failed" else "3 failed"},
        "denied_calls": ["Bash: start the game (denied)"] if denied else [],
        "report": os.environ.get("FAKE_CLAUDE_REPORT", "did the work"),
    },
    "permission_denials": [{"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {}}] if denied else [],
}))  # fmt: skip
