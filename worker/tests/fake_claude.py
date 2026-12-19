"""A stand-in for `claude -p` in the agent runner's tests. Acts out FAKE_CLAUDE_MODE:

  ok               commit a file, write .stamp, answer success
  denied-call      as ok, plus a permission denial in the result and in denied_calls
  no-stamp         as ok but never writes .stamp
  stamp-on-resume  writes .stamp only when resumed (--resume)
  usage-limit      an error result naming the usage limit, exit 1
  usage-limit-once as usage-limit when started with --session-id; as ok when resumed (--resume)
  crash            exit 3, nothing on stdout
  hang             sleep for 10 minutes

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
    time.sleep(600)
    sys.exit(0)
if mode == "usage-limit-once":
    mode = "ok" if resumed else "usage-limit"
if mode == "usage-limit":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                      "result": "Claude AI usage limit reached", "session_id": session}))  # fmt: skip
    sys.exit(1)
n = len(list(Path(".").glob("agent-*.txt")))
Path(f"agent-{n}.txt").write_text("work\n", encoding="utf-8")
if mode in ("ok", "denied-call", "check-failed") or (mode == "stamp-on-resume" and resumed):
    Path(".stamp").write_text("stamped\n", encoding="utf-8")
subprocess.run(["git", "add", "-A"], check=True)
subprocess.run(["git", "commit", "-q", "-m", "feat: fake agent work"], check=True)
denied = mode == "denied-call"
print(json.dumps({
    "type": "result", "subtype": "success", "is_error": False, "result": "done", "session_id": session,
    "structured_output": {
        "check": {"passed": mode != "check-failed", "summary": "all green" if mode != "check-failed" else "3 failed"},
        "denied_calls": ["Bash: start the game (denied)"] if denied else [],
        "report": "did the work",
    },
    "permission_denials": [{"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {}}] if denied else [],
}))  # fmt: skip
