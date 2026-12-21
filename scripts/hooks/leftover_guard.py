"""SubagentStop and Stop hook (ADRs 0132, 0133). At the main session's Stop it checks every agent-* worktree for
processes no longer owned by Claude Code (decide_main); the SubagentStop part below detects correctly, but Claude
Code does not act on its block when a subagent hands back (0133). SubagentStop: a subagent isolated in its own git worktree (.claude/worktrees/agent-<agent_id>) may
not stop while a process started from that worktree is still running (a demo server, a watcher, a test run left in
the background).

On 2026-12-20 a `fleet-review demo` server a builder started for a screenshot was found still running 34 hours later,
holding the worktree's files open. This hook names such processes and sends the subagent back to stop them. A second
stop is let through with a warning, so a process the agent cannot stop never traps it.

Reads the hook JSON on stdin; prints the block JSON, a systemMessage JSON, or nothing. Exit 0 always: a broken
guard fails open, because the cost of a missed leftover (one idle process) is far below a guard that stalls every
subagent.
"""

import json
import os
import re
import subprocess
import sys

MARK = "\\.claude\\worktrees\\"


def _norm(path: str) -> str:
    return path.replace("/", "\\").rstrip("\\").lower()


def worktree_of(cwd: str | None) -> str | None:
    """The worktree root (…\\.claude\\worktrees\\<name>) that cwd is inside, or None when cwd is not in one."""
    if not cwd:
        return None
    n = _norm(cwd)
    i = n.find(MARK)
    if i < 0:
        return None
    rest = n[i + len(MARK) :]
    name = rest.split("\\", 1)[0]
    if not name:
        return None
    return cwd.replace("/", "\\")[: i + len(MARK) + len(name)]


def _ancestors(procs: list[dict], me: int) -> set[int]:
    by_pid = {p["pid"]: p for p in procs}
    seen, pid = set(), me
    while pid and pid not in seen:
        seen.add(pid)
        pid = by_pid.get(pid, {}).get("ppid")
    return seen


def leftovers(procs: list[dict], worktree: str, me: int) -> list[dict]:
    """Processes whose executable or command line is inside the worktree, other than this hook and its ancestors."""
    root = _norm(worktree)
    # the path as a whole token: not inside a longer path before it, and ended by a separator, a space, a quote or
    # the end, so `git -C <wt> status` and `"<wt>"` count, and a sibling worktree `<wt>2` does not
    pattern = re.compile(r"(?<![\w\\])" + re.escape(root) + r"(?=$|[\\\s\"',;)\]>])")
    mine = _ancestors(procs, me)
    found = []
    for p in procs:
        if p["pid"] in mine:
            continue
        exe, cmd = _norm(p.get("exe") or ""), _norm(p.get("cmd") or "")
        if (exe + "\\").startswith(root + "\\") or pattern.search(cmd):
            found.append(p)
    return found


def _describe(found: list[dict]) -> str:
    return ", ".join(f"{p['name']} (pid {p['pid']})" for p in found)


def own_worktree(payload: dict) -> str | None:
    """The subagent's own worktree, or None. Only an isolated subagent's worktree (named agent-<agent_id>) is
    certainly its own: a non-isolated subagent's cwd is the parent's folder (measured 2026-12-20), which may be a
    worktree where the parent itself runs things, and blaming the subagent for those would block it wrongly."""
    wt, agent = worktree_of(payload.get("cwd")), payload.get("agent_id")
    if wt is None or not isinstance(agent, str) or not agent:
        return None
    return wt if _norm(wt).rsplit("\\", 1)[-1] == f"agent-{agent}".lower() else None


def decide(payload: dict, procs: list[dict], me: int) -> dict:
    wt = own_worktree(payload)
    if wt is None:
        return {}
    found = leftovers(procs, wt, me)
    if not found:
        return {}
    if payload.get("stop_hook_active"):
        return {
            "systemMessage": f"leftover_guard: still running from {wt}: {_describe(found)}. Stop them by id."
        }
    ids = ",".join(str(p["pid"]) for p in found)
    return {
        "decision": "block",
        "reason": (
            f"Processes you started from this worktree are still running: {_describe(found)}. Stop the ones you "
            f"started before handing back (PowerShell: Stop-Process -Id {ids}), then finish. If one is not yours "
            "or must keep running, say so in your hand-back."
        ),
    }


HARNESS_NAMES = {"claude.exe", "claude", "node.exe", "node"}


def worktrees_root(cwd: str) -> str:
    """The `.claude\\worktrees` folder of the repo that cwd is in (or inside one of whose worktrees)."""
    n = cwd.replace("/", "\\").rstrip("\\")
    i = n.lower().find(MARK)
    return (n[:i] if i >= 0 else n) + MARK.rstrip("\\")


def _harness(procs: list[dict], me: int) -> int | None:
    """The nearest ancestor of this hook that is Claude Code itself (its subagents' tools run under it)."""
    by_pid = {p["pid"]: p for p in procs}
    pid = by_pid.get(me, {}).get("ppid")
    seen = set()
    while pid and pid not in seen:
        seen.add(pid)
        p = by_pid.get(pid)
        if p is None:
            return None
        if (p.get("name") or "").lower() in HARNESS_NAMES:
            return pid
        pid = p.get("ppid")
    return None


def decide_main(payload: dict, procs: list[dict], me: int, agent_worktrees: list[str]) -> dict:
    """ADR 0133: at the main session's Stop, any process in a subagent's worktree that no longer descends from
    Claude Code is a leftover: a running subagent's tools are the harness's children, a leaked `nohup … &` or a
    server whose shell exited is not. Without the harness among this hook's ancestors, nothing is judged."""
    harness = _harness(procs, me)
    if harness is None:
        return {}
    found = []
    for wt in agent_worktrees:
        found += [p for p in leftovers(procs, wt, me) if harness not in _ancestors(procs, p["pid"])]
    if not found:
        return {}
    if payload.get("stop_hook_active"):
        return {
            "systemMessage": f"leftover_guard: still running from subagent worktrees: {_describe(found)}."
        }
    ids = ",".join(str(p["pid"]) for p in found)
    return {
        "decision": "block",
        "reason": (
            f"Processes left running in subagent worktrees, no longer owned by any running tool: {_describe(found)}. "
            f"Stop the ones your subagents started (PowerShell: Stop-Process -Id {ids}) and tell the user; if one "
            "must keep running, say why."
        ),
    }


def agent_worktrees(cwd: str) -> list[str]:
    root = worktrees_root(cwd)
    try:
        names = os.listdir(root)
    except OSError:
        return []
    return [os.path.join(root, n) for n in names if n.lower().startswith("agent-")]


def cim_rows(text: str) -> list[dict]:
    """ConvertTo-Json output (one object, or a list of them) as process rows."""
    rows = json.loads(text or "[]")
    rows = rows if isinstance(rows, list) else [rows]
    return [
        {"pid": d.get("ProcessId"), "ppid": d.get("ParentProcessId"), "name": d.get("Name") or "?",
         "exe": d.get("ExecutablePath"), "cmd": d.get("CommandLine")}
        for d in rows
    ]  # fmt: skip


def list_processes() -> list[dict]:
    """Every process with its parent, executable and command line. On Windows from CIM, which does not expose a
    process's working directory: a process started with the worktree only as its cwd (`npm run dev` run there, with
    no path in its command line) is not seen. Windows PowerShell writes a pipe in the OEM code page, so its output
    is switched to UTF-8 first; otherwise a non-ASCII path would be mangled and its process missed."""
    if os.name == "nt":
        ps = (
            "[Console]::OutputEncoding = [Text.UTF8Encoding]::new(); Get-CimInstance Win32_Process"
            " | Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine | ConvertTo-Json -Compress"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=True,
        )  # fmt: skip
        return cim_rows(r.stdout)
    out = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode(errors="replace")
            with open(f"/proc/{entry}/stat") as f:
                ppid = int(f.read().rsplit(")", 1)[1].split()[1])
            exe = os.readlink(f"/proc/{entry}/exe")
        except OSError:
            continue
        out.append(
            {"pid": int(entry), "ppid": ppid, "name": os.path.basename(exe), "exe": exe, "cmd": cmd}
        )
    return out


def main():
    payload = json.load(sys.stdin)
    if payload.get("hook_event_name") == "Stop":
        trees = agent_worktrees(payload.get("cwd") or os.getcwd())
        if not trees:
            return  # no subagent worktrees on disk: no process listing at all
        out = decide_main(payload, list_processes(), os.getpid(), trees)
        if out:
            print(json.dumps(out))
        return
    if own_worktree(payload) is None:
        return  # not an isolated subagent in its own worktree: no process listing at all
    out = decide(payload, list_processes(), os.getpid())
    if out:
        print(json.dumps(out))


def run() -> int:
    try:
        main()
    except Exception as e:  # noqa: BLE001  fail open, see the module docstring
        print(f"leftover_guard: failed open ({type(e).__name__}: {e})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(run())
