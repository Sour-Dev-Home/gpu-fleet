"""SubagentStop and Stop hook (ADRs 0132, 0133).

Stop (0133): at the main session's stop, processes inside agent-* worktrees that no running subagent owns (decide_main).
Claude Code does not act on the SubagentStop block below when a subagent hands back, which is why this exists.

SubagentStop (0132): a subagent isolated in its own git worktree (.claude/worktrees/agent-<agent_id>) may not
stop while a process started from that worktree is still running (a demo server, a watcher, a test run left in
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
from pathlib import Path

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


LOCK_PID = re.compile(r"\(pid (\d+)\)")


def _running(tree: dict, procs: list[dict]) -> bool:
    """A subagent is still running while its worktree is locked by a live Claude Code (any session's): Claude Code
    writes `claude agent agent-<id> (pid <its pid>)` into the lock and drops the lock when the subagent ends. The
    parent chain cannot tell instead: Git Bash starts native programs from a short-lived process, so a running
    builder's pytest has a dead parent, just like a leaked `nohup` (ADR 0133)."""
    pid = tree.get("lock_pid")
    return pid is not None and any(
        p["pid"] == pid and (p.get("name") or "").lower().startswith("claude") for p in procs
    )


def decide_main(payload: dict, procs: list[dict], me: int, trees: list[dict]) -> dict:
    """ADR 0133: at the main session's Stop, a process inside a subagent worktree that no running subagent owns
    (the worktree is unlocked, or locked by a pid that is no longer Claude Code) is a leftover."""
    found, unowned = [], set()
    for t in trees:
        if not _running(t, procs):
            here = leftovers(procs, t["path"], me)
            found += here
            if here:
                unowned.add(t["path"])
    if not found:
        return {}
    if payload.get("stop_hook_active"):
        return {
            "systemMessage": f"leftover_guard: still running from subagent worktrees: {_describe(found)}."
        }
    ids = ",".join(str(p["pid"]) for p in found)
    adopt_cmds = "; ".join(f"python {Path(__file__).as_posix()} adopt {t}" for t in sorted(unowned))
    return {
        "decision": "block",
        "reason": (
            f"Processes are running in subagent worktrees that no running subagent owns: {_describe(found)}. If "
            f"your subagents started them, stop them (PowerShell: Stop-Process -Id {ids}) and tell the user. If "
            f"you started them yourself and they must keep running, adopt the worktree ({adopt_cmds}). Otherwise, "
            "tell the user."
        ),
    }


ADOPT_REASON = "claude main session (pid {pid})"


def session_pid(procs: list[dict], me: int) -> int | None:
    """The Claude Code running this command: the nearest ancestor named claude*, or None (a broken parent chain)."""
    by_pid = {p["pid"]: p for p in procs}
    seen, pid = set(), by_pid.get(me, {}).get("ppid")
    while pid and pid not in seen:
        seen.add(pid)
        p = by_pid.get(pid)
        if p is None:
            return None
        if (p.get("name") or "").lower().startswith("claude"):
            return pid
        pid = p.get("ppid")
    return None


def adopt(path: str, lock_pid: int | None, procs: list[dict], me: int, git) -> tuple[int, str]:
    """ADR 0138: the main session takes over a subagent worktree it runs work in, by locking it with its own Claude
    Code's pid, the way Claude Code locks a running subagent's. Then decide_main counts its processes as owned until
    that Claude Code exits. `git(args)` returns (returncode, stderr). Returns (exit code, message)."""
    # the last part by hand: Path().name reads a whole C:\ path as one name off Windows
    if not _norm(path).rsplit("\\", 1)[-1].startswith("agent-"):
        return 1, f"not a subagent worktree (agent-*), so the guard never checks it: {path}"
    mine = session_pid(procs, me)
    if mine is None:
        return 1, "no Claude Code above this command; run it from a Claude Code session's shell"
    if lock_pid == mine:
        return 0, f"already owned by this session (pid {mine})"
    if lock_pid is not None and _running({"lock_pid": lock_pid}, procs):
        return (
            1,
            f"locked by another running Claude Code (pid {lock_pid}); its subagent may still be working",
        )
    steps = (
        [["worktree", "unlock", path]] if lock_pid is not None else []
    )  # a lock naming a dead pid
    steps.append(["worktree", "lock", "--reason", ADOPT_REASON.format(pid=mine), path])
    for args in steps:
        code, err = git(args)
        if code:
            return 1, f"git {' '.join(args[:2])} failed: {err.strip()}"
    return (
        0,
        f"adopted {path} for this session (pid {mine}); `git worktree unlock` it before removing it",
    )


def _git(args: list[str]) -> tuple[int, str]:
    r = subprocess.run(["git", *args], check=False, capture_output=True, text=True)
    return r.returncode, r.stderr


def _worktrees_dir(cwd: str) -> Path | None:
    """The repo's `.claude/worktrees`, from the repo, any folder below it, or inside one of its worktrees."""
    p = Path(cwd)
    parts = [s.lower() for s in p.parts]
    for i in range(len(parts) - 1):
        if parts[i] == ".claude" and parts[i + 1] == "worktrees":
            return Path(*p.parts[: i + 2])
    for d in (p, *p.parents):
        if (d / ".claude" / "worktrees").is_dir():
            return d / ".claude" / "worktrees"
    return None


def _lock_pid(wt: Path) -> int | None:
    """The pid in the worktree's git lock (`<wt>/.git` names the gitdir that holds `locked`), or None."""
    try:
        line = (wt / ".git").read_text(encoding="utf-8").strip()
        if not line.startswith("gitdir:"):
            return None
        # a relative gitdir (worktree.useRelativePaths) is relative to the worktree; joining keeps an absolute one
        lock = (wt / line.split(":", 1)[1].strip()) / "locked"
        m = LOCK_PID.search(lock.read_text(encoding="utf-8")) if lock.is_file() else None
    except (
        OSError,
        ValueError,
    ):  # ValueError: a lock that is not UTF-8 fails this worktree, not the whole stop
        return None
    return int(m.group(1)) if m else None


def agent_worktrees(cwd: str) -> list[dict]:
    """The repo's subagent worktree folders (agent-*), each with the pid that locks it, if any. A folder that is no
    longer a git worktree (a removal that left files behind) is listed too, unlocked."""
    root = _worktrees_dir(cwd)
    if root is None:
        return []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    return [
        {"path": str(root / n), "lock_pid": _lock_pid(root / n)}
        for n in names
        if n.lower().startswith("agent-") and (root / n).is_dir()
    ]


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


def adopt_cli(path: str) -> int:
    wt = Path(path).resolve()
    code, msg = adopt(str(wt), _lock_pid(wt), list_processes(), os.getpid(), _git)
    print(f"leftover_guard: {msg}", file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    if sys.argv[1:2] == ["adopt"] and len(sys.argv) == 3:
        sys.exit(adopt_cli(sys.argv[2]))
    sys.exit(run())
