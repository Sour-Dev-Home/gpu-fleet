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
# A running subagent is told apart by its worktree's lock, which Claude Code writes as
# `claude agent agent-<id> (pid <claude.exe pid>)` and drops when the subagent ends (measured 2026-12-20). The parent
# chain cannot tell: Git Bash starts native programs from a short-lived process, so a running builder's pytest has a
# dead parent, exactly like a leaked `nohup` (found by review, live).
TREES = r"C:\repo\.claude\worktrees"
OTHER = TREES + r"\agent-b00000000000000001"
CLAUDE, ME = 5, 99


def main_stop(cwd=r"C:\repo", **extra):
    return {"hook_event_name": "Stop", "cwd": cwd, **extra}


def tree(path=OTHER, lock_pid=None):
    return {"path": path, "lock_pid": lock_pid}


def test_an_orphan_in_an_unlocked_subagent_worktree_blocks_the_main_sessions_stop():
    procs = [proc(40, "nohup.exe", cmd="nohup python x " + OTHER, ppid=4321),
             proc(41, cmd="python -c sleep " + OTHER.replace("\\", "/"), ppid=40)]  # fmt: skip
    out = guard.decide_main(main_stop(), procs, ME, [tree()])
    assert out["decision"] == "block" and "Stop-Process -Id 40,41" in out["reason"]


def test_a_worktree_locked_by_a_live_claude_is_a_running_subagent_even_with_a_broken_parent_chain():
    # any session's claude: the lock names the session that owns the subagent, not necessarily this one
    procs = [
        proc(CLAUDE, "claude.exe"),
        proc(25916, "pytest.exe", exe=OTHER + r"\.venv\Scripts\pytest.exe", ppid=60696),
    ]
    assert guard.decide_main(main_stop(), procs, ME, [tree(lock_pid=CLAUDE)]) == {}


def test_a_lock_naming_a_dead_or_unrelated_pid_does_not_protect_the_worktree():
    leak = proc(40, cmd="python " + OTHER, ppid=4321)
    assert (
        guard.decide_main(main_stop(), [leak], ME, [tree(lock_pid=CLAUDE)])["decision"] == "block"
    )
    reused = [leak, proc(CLAUDE, "notepad.exe")]  # the pid now belongs to something else
    assert (
        guard.decide_main(main_stop(), reused, ME, [tree(lock_pid=CLAUDE)])["decision"] == "block"
    )


def test_a_second_main_stop_is_let_through_with_a_warning():
    procs = [proc(40, cmd="python " + OTHER, ppid=4321)]
    out = guard.decide_main(main_stop(stop_hook_active=True), procs, ME, [tree()])
    assert "decision" not in out and "pid 40" in out["systemMessage"]


def make_worktree(root, name, lock=None):
    """A worktree folder as git lays it out: `<wt>/.git` names its gitdir, which holds `locked` while locked."""
    wt = root / ".claude" / "worktrees" / name
    wt.mkdir(parents=True)
    gitdir = root / ".git" / "worktrees" / name
    gitdir.mkdir(parents=True)
    (wt / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
    if lock is not None:
        (gitdir / "locked").write_text(lock, encoding="utf-8")
    return wt


def test_the_repo_s_subagent_worktrees_are_found_from_the_repo_a_subfolder_or_a_worktree(tmp_path):
    (tmp_path / "scripts").mkdir()
    a = make_worktree(tmp_path, "agent-a1", lock=f"claude agent agent-a1 (pid {CLAUDE})")
    make_worktree(tmp_path, "feat-x")
    (
        tmp_path / ".claude" / "worktrees" / "agent-stale"
    ).mkdir()  # no longer a git worktree: no .git file
    want = sorted(
        [(str(a), CLAUDE), (str(tmp_path / ".claude" / "worktrees" / "agent-stale"), None)]
    )
    for cwd in (tmp_path, tmp_path / "scripts", a / "scripts"):
        got = sorted((t["path"], t["lock_pid"]) for t in guard.agent_worktrees(str(cwd)))
        assert got == want, cwd


def test_a_relative_gitdir_and_an_unreadable_lock_are_read_from_the_worktree(tmp_path, monkeypatch):
    wt = make_worktree(tmp_path, "agent-rel", lock=f"claude agent agent-rel (pid {CLAUDE})\r\n")
    (wt / ".git").write_text("gitdir: ../../../.git/worktrees/agent-rel\r\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path / ".claude")  # the hook's cwd must not matter
    assert guard._lock_pid(wt) == CLAUDE
    (tmp_path / ".git" / "worktrees" / "agent-rel" / "locked").write_bytes(b"\xff\xfe pid")
    assert guard._lock_pid(wt) is None


def test_outside_any_repo_there_are_no_subagent_worktrees(tmp_path):
    assert guard.agent_worktrees(str(tmp_path)) == []


def test_a_main_stop_with_no_subagent_worktrees_lists_no_processes(monkeypatch, capsys, tmp_path):
    make_worktree(tmp_path, "feat-x")  # a named worktree is not a subagent's
    monkeypatch.setattr(guard, "list_processes", lambda: pytest.fail("listed processes"))
    assert run_main(monkeypatch, capsys, json.dumps(main_stop(cwd=str(tmp_path)))) == (0, "", "")


def test_a_main_stop_blocks_on_an_unlocked_worktree_and_spares_a_locked_one(
    monkeypatch, capsys, tmp_path
):
    live = make_worktree(tmp_path, "agent-live", lock=f"claude agent agent-live (pid {CLAUDE})")
    done = make_worktree(tmp_path, "agent-done")
    procs = [proc(CLAUDE, "claude.exe"), proc(40, cmd=f"python {live}", ppid=4321),
             proc(41, cmd=f"python {done.as_posix()}", ppid=4321)]  # fmt: skip
    monkeypatch.setattr(guard, "list_processes", lambda: procs)
    code, out, _ = run_main(monkeypatch, capsys, json.dumps(main_stop(cwd=str(tmp_path))))
    assert code == 0 and "Stop-Process -Id 41)" in json.loads(out)["reason"]


# ADR 0138: the main session adopts a subagent worktree it runs work in, by locking it with its own Claude Code's pid.
SESSION = [proc(CLAUDE, "claude.exe", ppid=1), proc(60, "pwsh.exe", ppid=CLAUDE), proc(ME, ppid=60)]


class Git:
    """Records git calls; answers each with (returncode, stderr)."""

    def __init__(self, *answers):
        self.calls, self.answers = [], list(answers)

    def __call__(self, args):
        self.calls.append(args)
        return self.answers.pop(0) if self.answers else (0, "")


def test_the_session_is_the_nearest_claude_above_the_command():
    nested = [
        *SESSION,
        proc(7, "claude.exe", ppid=ME),
        proc(8, ppid=7),
    ]  # an agent job's claude below
    assert guard.session_pid(SESSION, ME) == CLAUDE
    assert guard.session_pid(nested, 8) == 7
    assert guard.session_pid([proc(ME, ppid=4321)], ME) is None  # chain broken before any claude


def test_adopting_an_unlocked_worktree_locks_it_with_this_sessions_pid():
    git = Git()
    code, _ = guard.adopt(OTHER, None, SESSION, ME, git)
    assert code == 0
    assert git.calls == [
        ["worktree", "lock", "--reason", f"claude main session (pid {CLAUDE})", OTHER]
    ]


def test_an_adopted_worktree_is_owned_so_its_processes_do_not_block_the_stop():
    reason = f"claude main session (pid {CLAUDE})"
    pid = int(guard.LOCK_PID.search(reason).group(1))
    procs = [*SESSION, proc(40, cmd="python -m pytest " + OTHER, ppid=4321)]
    assert guard.decide_main(main_stop(), procs, ME, [tree(lock_pid=pid)]) == {}


def test_a_stale_lock_is_replaced():
    git = Git()
    code, _ = guard.adopt(OTHER, 4444, SESSION, ME, git)  # 4444 is not running
    assert code == 0 and [c[1] for c in git.calls] == ["unlock", "lock"]


def test_a_worktree_this_session_already_owns_is_left_as_it_is():
    git = Git()
    assert guard.adopt(OTHER, CLAUDE, SESSION, ME, git)[0] == 0 and git.calls == []


def test_a_worktree_another_running_claude_owns_is_refused():
    other = [*SESSION, proc(77, "claude.exe")]
    git = Git()
    code, msg = guard.adopt(OTHER, 77, other, ME, git)
    assert code == 1 and "77" in msg and git.calls == []


def test_without_a_claude_above_it_nothing_is_locked():
    git = Git()
    code, _ = guard.adopt(OTHER, None, [proc(ME, ppid=4321)], ME, git)
    assert code == 1 and git.calls == []


def test_only_subagent_worktrees_are_adopted():
    git = Git()
    assert guard.adopt(TREES + r"\feat-x", None, SESSION, ME, git)[0] == 1 and git.calls == []


def test_a_git_failure_is_reported():
    code, msg = guard.adopt(OTHER, None, SESSION, ME, Git((128, "fatal: already locked")))
    assert code == 1 and "already locked" in msg


def test_the_block_names_the_adopt_command_for_each_worktree():
    procs = [proc(40, cmd="python " + OTHER, ppid=4321)]
    reason = guard.decide_main(main_stop(), procs, ME, [tree()])["reason"]
    assert f"leftover_guard.py adopt {OTHER}" in reason


@pytest.mark.skipif(os.name == "nt", reason="the /proc listing is the Linux path")
def test_the_proc_listing_finds_this_test_process():
    mine = [p for p in guard.list_processes() if p["pid"] == os.getpid()]
    assert len(mine) == 1 and mine[0]["ppid"] == os.getppid() and "pytest" in mine[0]["cmd"]
