"""scripts/hooks/leftover_guard.py (ADR 0132): a subagent working in a worktree may not stop while a process it
started from that worktree is still running."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "leftover_guard", ROOT / "scripts" / "hooks" / "leftover_guard.py"
)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

WT = r"C:\repo\.claude\worktrees\feat-x"
AGENT = "a9af679d92a8986b8"
AWT = r"C:\repo\.claude\worktrees\agent-" + AGENT  # an isolated subagent's own worktree


def stop(cwd=AWT, **extra):
    return {"cwd": cwd, "agent_id": AGENT, **extra}


def proc(pid, name="python.exe", exe=None, cmd="", ppid=1):
    return {"pid": pid, "ppid": ppid, "name": name, "exe": exe, "cmd": cmd}


def test_a_process_running_from_the_worktree_is_a_leftover():
    procs = [proc(10, "fleet-review.exe", exe=WT + r"\review\.venv\Scripts\fleet-review.exe")]
    assert [p["pid"] for p in guard.leftovers(procs, WT, me=99)] == [10]


def test_a_command_line_naming_the_worktree_with_forward_slashes_and_other_case_is_a_leftover():
    procs = [proc(11, cmd="python C:/Repo/.claude/WORKTREES/feat-x/serve.py --port 8000")]
    assert [p["pid"] for p in guard.leftovers(procs, WT, me=99)] == [11]


def test_a_sibling_worktree_whose_name_starts_the_same_is_not_a_leftover():
    procs = [proc(12, exe=r"C:\repo\.claude\worktrees\feat-x2\run.exe")]
    assert guard.leftovers(procs, WT, me=99) == []


def test_the_hook_itself_and_the_shell_that_runs_it_are_not_leftovers():
    procs = [
        proc(50, "bash.exe", cmd=f"bash -c python {WT}/scripts/hooks/leftover_guard.py", ppid=1),
        proc(51, "python.exe", cmd=f"python {WT}/scripts/hooks/leftover_guard.py", ppid=50),
    ]
    assert guard.leftovers(procs, WT, me=51) == []


def test_only_a_subagent_in_a_worktree_is_checked():
    assert guard.worktree_of(WT + r"\worker") == WT
    assert guard.worktree_of(r"C:\repo") is None
    assert guard.worktree_of(r"C:\repo\.claude\worktrees") is None


def test_a_leftover_blocks_the_stop_with_its_id_and_how_to_stop_it():
    out = guard.decide(
        stop(), [proc(10, "node.exe", exe=AWT + r"\node_modules\.bin\node.exe")], me=99
    )
    assert out["decision"] == "block"
    assert "10" in out["reason"] and "node.exe" in out["reason"] and "Stop-Process" in out["reason"]


def test_a_second_stop_is_let_through_with_a_warning_so_the_agent_is_never_trapped():
    out = guard.decide(stop(stop_hook_active=True), [proc(10, exe=AWT + r"\x.exe")], me=99)
    assert "decision" not in out and "10" in out["systemMessage"]


def test_no_leftover_and_no_worktree_say_nothing():
    assert guard.decide(stop(), [], me=99) == {}
    assert guard.decide(stop(cwd=r"C:\repo"), [proc(10, exe=WT + r"\x.exe")], me=99) == {}


def test_a_subagent_that_inherited_someone_elses_worktree_is_not_blamed_for_its_processes():
    # measured 2026-12-20: a non-isolated subagent's cwd is the parent's folder, here a worktree the parent works in
    assert guard.decide(stop(cwd=WT), [proc(10, exe=WT + r"\x.exe")], me=99) == {}
    assert (
        guard.decide({"cwd": AWT}, [proc(10, exe=AWT + r"\x.exe")], me=99) == {}
    )  # no agent_id: cannot attribute
