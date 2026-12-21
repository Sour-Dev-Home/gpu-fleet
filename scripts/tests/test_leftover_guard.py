"""scripts/hooks/leftover_guard.py (ADR 0132): a subagent working in a worktree may not stop while a process it
started from that worktree is still running."""

import importlib.util
import io
import json
import os
import sys
from pathlib import Path

import pytest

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


@pytest.mark.parametrize(
    "cmd",
    [
        r"git -C C:\repo\.claude\worktrees\feat-x status",  # the path, then a space
        r'python "C:\repo\.claude\worktrees\feat-x"',  # the path, then a quote
        r"node --prefix=C:\repo\.claude\worktrees\feat-x run dev",  # after an =
        r"serve C:\repo\.claude\worktrees\feat-x",  # at the end
        r"node C:\repo\.claude\worktrees\feat-x;echo",  # then punctuation
        r"run(C:\repo\.claude\worktrees\feat-x)",
    ],
)
def test_the_worktree_path_counts_however_the_command_line_ends_it(cmd):
    assert [p["pid"] for p in guard.leftovers([proc(13, cmd=cmd)], WT, me=99)] == [13]


def test_the_worktree_path_inside_a_longer_path_is_not_a_match():
    procs = [proc(14, cmd=r"copy D:\mirror\C:\repo\.claude\worktrees\feat-x\a.txt")]
    assert guard.leftovers(procs, WT, me=99) == []


def test_one_process_or_many_from_cim_become_the_same_rows():
    one = '{"ProcessId": 5, "ParentProcessId": 1, "Name": "a.exe", "ExecutablePath": null, "CommandLine": null}'
    assert guard.cim_rows(one) == [{"pid": 5, "ppid": 1, "name": "a.exe", "exe": None, "cmd": None}]
    assert len(guard.cim_rows("[" + one + "," + one + "]")) == 2
    assert guard.cim_rows("") == []


def run_main(monkeypatch, capsys, stdin):
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = guard.run()
    out = capsys.readouterr()
    return code, out.out, out.err


def test_bad_input_fails_open_with_a_note_on_stderr(monkeypatch, capsys):
    code, out, err = run_main(monkeypatch, capsys, "not json")
    assert (code, out) == (0, "") and "failed open" in err


def test_a_failing_process_listing_fails_open(monkeypatch, capsys):
    def boom():
        raise RuntimeError("cim unavailable")

    monkeypatch.setattr(guard, "list_processes", boom)
    code, out, err = run_main(monkeypatch, capsys, json.dumps(stop()))
    assert (code, out) == (0, "") and "cim unavailable" in err


def test_a_stop_outside_its_own_worktree_lists_no_processes(monkeypatch, capsys):
    monkeypatch.setattr(guard, "list_processes", lambda: pytest.fail("listed processes"))
    assert run_main(monkeypatch, capsys, json.dumps(stop(cwd=WT))) == (0, "", "")


def test_a_leftover_prints_the_block(monkeypatch, capsys):
    monkeypatch.setattr(guard, "list_processes", lambda: [proc(10, exe=AWT + r"\x.exe")])
    code, out, _ = run_main(monkeypatch, capsys, json.dumps(stop()))
    assert code == 0 and json.loads(out)["decision"] == "block"


# ADR 0133: Claude Code does not act on a SubagentStop block when a subagent ends by handing back (measured
# 2026-12-20), so the main session's own Stop runs the check over every subagent worktree.
TREES = r"C:\repo\.claude\worktrees"
OTHER = TREES + r"\agent-b00000000000000001"
HARNESS, ME = 5, 99  # claude.exe, and this hook (a child of a shell the harness started)


def main_stop(cwd=r"C:\repo", **extra):
    return {"hook_event_name": "Stop", "cwd": cwd, **extra}


def session(*more):
    """The harness and this hook's chain: claude.exe (5) -> bash (6) -> python hook (99)."""
    return [
        proc(HARNESS, "claude.exe", ppid=1),
        proc(6, "bash.exe", ppid=HARNESS),
        proc(ME, ppid=6),
        *more,
    ]


def test_the_worktrees_folder_is_found_from_the_repo_or_from_inside_a_worktree():
    assert guard.worktrees_root(r"C:\repo") == TREES
    assert guard.worktrees_root(r"C:\repo\.claude\worktrees\feat-x\scripts") == TREES


def test_an_orphan_in_a_subagent_worktree_blocks_the_main_sessions_stop():
    procs = session(proc(40, "nohup.exe", cmd="nohup python x " + OTHER, ppid=4321),  # its shell has exited
                    proc(41, cmd="python -c sleep " + OTHER.replace("\\", "/"), ppid=40))  # fmt: skip
    out = guard.decide_main(main_stop(), procs, ME, [OTHER])
    assert out["decision"] == "block" and "Stop-Process -Id 40,41" in out["reason"]


def test_a_running_subagents_processes_descend_from_the_harness_and_are_not_leftovers():
    procs = session(
        proc(7, "bash.exe", ppid=HARNESS), proc(50, cmd="bash scripts/check.sh " + OTHER, ppid=7)
    )
    assert guard.decide_main(main_stop(), procs, ME, [OTHER]) == {}


def test_a_second_main_stop_is_let_through_with_a_warning():
    procs = session(proc(40, cmd="python " + OTHER, ppid=4321))
    out = guard.decide_main(main_stop(stop_hook_active=True), procs, ME, [OTHER])
    assert "decision" not in out and "pid 40" in out["systemMessage"]


def test_without_the_harness_among_its_ancestors_the_main_check_fails_open():
    procs = [
        proc(6, "bash.exe", ppid=1),
        proc(ME, ppid=6),
        proc(40, cmd="python " + OTHER, ppid=4321),
    ]
    assert guard.decide_main(main_stop(), procs, ME, [OTHER]) == {}


def test_a_main_stop_with_no_subagent_worktrees_lists_no_processes(monkeypatch, capsys, tmp_path):
    (tmp_path / ".claude" / "worktrees" / "feat-x").mkdir(
        parents=True
    )  # a named worktree is not a subagent's
    monkeypatch.setattr(guard, "list_processes", lambda: pytest.fail("listed processes"))
    assert run_main(monkeypatch, capsys, json.dumps(main_stop(cwd=str(tmp_path)))) == (0, "", "")


def test_a_main_stop_lists_the_subagent_worktrees_on_disk(monkeypatch, capsys, tmp_path):
    wt = tmp_path / ".claude" / "worktrees" / "agent-c1"
    wt.mkdir(parents=True)
    monkeypatch.setattr(
        guard, "list_processes", lambda: session(proc(40, cmd=f"python {wt}", ppid=4321))
    )
    monkeypatch.setattr(guard.os, "getpid", lambda: ME)
    code, out, _ = run_main(monkeypatch, capsys, json.dumps(main_stop(cwd=str(tmp_path))))
    assert code == 0 and json.loads(out)["decision"] == "block"


@pytest.mark.skipif(os.name == "nt", reason="the /proc listing is the Linux path")
def test_the_proc_listing_finds_this_test_process():
    mine = [p for p in guard.list_processes() if p["pid"] == os.getpid()]
    assert len(mine) == 1 and mine[0]["ppid"] == os.getppid() and "pytest" in mine[0]["cmd"]
