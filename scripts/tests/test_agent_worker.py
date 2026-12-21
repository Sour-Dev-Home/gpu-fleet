"""scripts/agent-worker (ADR 0117): the PreToolUse guards a headless agent gets on a worker, checked case by case
from their data files, and the setup script that registers them in a project's Claude config folder."""

import importlib.util
import io
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOKS = ROOT / "scripts" / "agent-worker" / "hooks"
SETUP = ROOT / "scripts" / "agent-worker" / "setup.ps1"
PWSH = shutil.which("pwsh")


def decide(hook: str, tool: str, command: str) -> str:
    stdin = json.dumps({"tool_name": tool, "tool_input": {"command": command}})
    r = subprocess.run(
        [sys.executable, str(HOOKS / hook)], input=stdin, capture_output=True, text=True, check=True
    )
    if not r.stdout.strip():
        return "allow"
    return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]


def cases(name: str):
    # a case is [want, command] (run as Bash and as PowerShell) or [want, command, tool] (that tool only)
    rows = json.loads((HOOKS / name).read_text(encoding="utf-8"))
    return [pytest.param(want, cmd, tool, id=f"{tool}:{want}:{cmd[:40]!r}")
            for want, cmd, *only in rows for tool in (only or ["Bash", "PowerShell"])]  # fmt: skip


@pytest.mark.parametrize("want, command, tool", cases("no_game_launch.cases.json"))
def test_the_game_launch_guard(want, command, tool):
    assert decide("no_game_launch.py", tool, command) == want


@pytest.mark.parametrize("want, command, tool", cases("no_git_stash.cases.json"))
def test_the_stash_guard(want, command, tool):
    assert decide("no_git_stash.py", tool, command) == want


@pytest.mark.parametrize("hook", ["no_game_launch.py", "no_git_stash.py"])
@pytest.mark.parametrize("stdin", ["not json", "", "[1, 2]", '"text"', "null"])
def test_a_hook_that_cannot_read_the_tool_call_denies(hook, stdin):
    r = subprocess.run(
        [sys.executable, str(HOOKS / hook)], input=stdin, capture_output=True, text=True, check=True
    )
    out = json.loads(r.stdout)["hookSpecificOutput"]
    assert (
        out["permissionDecision"] == "deny" and "could not read" in out["permissionDecisionReason"]
    )


@pytest.mark.parametrize("hook", ["no_game_launch.py", "no_git_stash.py"])
@pytest.mark.parametrize("payload", [{}, {"tool_input": {}}, {"tool_input": {"file_path": "x"}}])
def test_a_tool_call_without_a_command_is_allowed(hook, payload):
    r = subprocess.run([sys.executable, str(HOOKS / hook)], input=json.dumps(payload), capture_output=True,
                       text=True, check=True)  # fmt: skip
    assert r.stdout == ""


def run_hook(hook: str, payload: dict) -> str:
    r = subprocess.run([sys.executable, str(HOOKS / hook)], input=json.dumps(payload), capture_output=True,
                       text=True, check=True)  # fmt: skip
    return r.stdout


@pytest.mark.parametrize("hook", ["no_game_launch.py", "no_git_stash.py"])
@pytest.mark.parametrize(
    "tool_input",
    [
        None,
        "git stash",
        ["git stash"],
        7,
        {"command": None},
        {"command": ["git", "stash"]},
        {"command": 5},
    ],
)
def test_a_tool_input_or_command_of_the_wrong_type_denies(hook, tool_input):
    out = json.loads(run_hook(hook, {"tool_input": tool_input}))["hookSpecificOutput"]
    assert (
        out["permissionDecision"] == "deny" and "could not read" in out["permissionDecisionReason"]
    )


def test_the_stash_deny_message_says_not_to_reach_the_result_another_way():
    out = json.loads(run_hook("no_git_stash.py", {"tool_input": {"command": "git stash"}}))
    assert (
        "Do not reach the same result another way"
        in out["hookSpecificOutput"]["permissionDecisionReason"]
    )


@pytest.mark.parametrize(
    "command",
    [
        "git " + "-c a=b " * 20000,
        ";" * 100000 + "a=" * 50000,
        "a=a" * 50000 + " git stash",
        "$s " + "= " * 50000,
        "(" * 100000,
        "if true; then " * 20000 + "x",
        "git " + "--x=y " * 50000 + "log",
    ],
)
def test_the_stash_guard_finishes_quickly_on_a_hostile_command(command):
    start = time.monotonic()
    run_hook("no_git_stash.py", {"tool_input": {"command": command}})
    assert time.monotonic() - start < 5


def load_hook(name: str):
    spec = importlib.util.spec_from_file_location(name[:-3], HOOKS / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "command",
    [
        "$a= " * 20000 + "x",
        "git" + ' -c "x"' * 20000,
        "git" + " --git-dir" * 20000,
        "\n" * 100000,
        '"' * 100000,
        "(" * 100000,
        "`" * 100000,
        "$(" * 100000,
        "${" * 100000,
    ],
    ids=[
        "assign",
        "dash-c",
        "git-dir",
        "newlines",
        "dquote",
        "paren",
        "backtick",
        "subst",
        "brace",
    ],
)
@pytest.mark.parametrize("tool", ["Bash", "PowerShell", ""])
def test_the_stash_scanner_takes_under_a_second_on_a_hostile_command(command, tool):
    scan = load_hook("no_git_stash.py").writes_stash
    start = time.perf_counter()
    scan(command, tool)
    assert time.perf_counter() - start < 1


def test_a_bug_in_the_scanner_denies_the_call(monkeypatch, capsys):
    hook = load_hook("no_git_stash.py")

    def broken(text, tool):
        raise IndexError("scanner bug")

    monkeypatch.setattr(hook, "writes_stash", broken)
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"tool_input": {"command": "ls"}}'))
    hook.main()
    out = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert (
        out["permissionDecision"] == "deny" and "could not read" in out["permissionDecisionReason"]
    )


def setup(config_dir: Path, deny: tuple[str, ...], python: str) -> dict:
    # -Command, not -File: a -File run cannot bind a string[] parameter from more than one value
    quoted = ",".join("'" + d + "'" for d in deny)
    deny_arg = f" -DenyDir {quoted}" if deny else ""
    command = f"& '{SETUP}' -ConfigDir '{config_dir}'{deny_arg} -Python '{python}'"
    subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command", command],
                   check=True, capture_output=True, text=True)  # fmt: skip
    return json.loads((config_dir / "settings.json").read_text(encoding="utf-8"))


@pytest.mark.skipif(PWSH is None, reason="PowerShell 7 is not installed")
def test_setup_registers_the_guards_and_denies_and_keeps_the_rest(tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "settings.json").write_text(json.dumps({
        "model": "sonnet", "permissions": {"deny": ["Read(./.env)"]},
        "hooks": {"PreToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "keep-me"}]}]},
    }), encoding="utf-8")  # fmt: skip
    args = (("D:\\Games\\Metaphor", "/srv/saves"), "py")
    s = setup(cfg, *args)
    assert s["model"] == "sonnet"
    assert s["permissions"]["deny"] == [
        "Read(./.env)", "Edit(//d/Games/Metaphor/**)", "Write(//d/Games/Metaphor/**)",
        "Edit(//srv/saves/**)", "Write(//srv/saves/**)",
    ]  # fmt: skip
    pre = s["hooks"]["PreToolUse"]
    assert pre[0]["hooks"][0]["command"] == "keep-me"
    ours = [e for e in pre if e["matcher"] == "Bash|PowerShell"]
    assert len(ours) == 1
    commands = [h["command"] for h in ours[0]["hooks"]]
    assert (
        all(c.startswith('"py" ') and "fleet-hooks" in c for c in commands) and len(commands) == 2
    )
    assert (cfg / "fleet-hooks" / "no_game_launch.py").is_file() and (
        cfg / "fleet-hooks" / "no_git_stash.py"
    ).is_file()
    assert setup(cfg, *args) == s  # a second run changes nothing


@pytest.mark.skipif(PWSH is None, reason="PowerShell 7 is not installed")
def test_setup_keeps_a_guard_added_by_hand_beside_its_own(tmp_path):
    # the laptop's settings on 2026-12-21: heavy_guard (ADR 0130) sits in the same hooks list as this script's two
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    heavy = {
        "type": "command",
        "command": '"py" "C:/clone/scripts/hooks/heavy_guard.py"',
        "timeout": 9,
    }
    old = [{"type": "command", "command": f'"old" "C:/cfg/fleet-hooks/{n}"'}
           for n in ("no_game_launch.py", "no_git_stash.py")]  # fmt: skip
    (cfg / "settings.json").write_text(json.dumps({
        "permissions": {"deny": ["Edit(//d/Games/**)"]},
        "hooks": {"PreToolUse": [{"matcher": "Bash|PowerShell", "hooks": [*old, heavy]}]},
    }), encoding="utf-8")  # fmt: skip
    s = setup(cfg, (), "py")
    pre = s["hooks"]["PreToolUse"]
    assert pre[0] == {"matcher": "Bash|PowerShell", "hooks": [heavy]}
    assert len(pre) == 2 and [h["command"].startswith('"py" ') for h in pre[1]["hooks"]] == [
        True,
        True,
    ]
    assert s["permissions"]["deny"] == ["Edit(//d/Games/**)"]
    assert setup(cfg, (), "py") == s  # a second run changes nothing


@pytest.mark.skipif(PWSH is None, reason="PowerShell 7 is not installed")
def test_setup_removes_only_its_own_two_files_in_a_folder_named_fleet_hooks(tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    mine = [
        "py C:/clone/my-fleet-hooks/mine.py",
        "py C:/cfg/fleet-hooks/mine.py",
        "py C:/cfg/fleet-hooks-old/no_git_stash.py",
        "py C:/cfg/fleet-hooks/no_git_stash.py.bak",
        "py C:/cfg/fleet-hooks/no_git_stash.py-old",
        "py C:/my fleet-hooks/no_git_stash.py",
        "py C:/x+fleet-hooks/no_git_stash.py",
    ]
    old = [
        r'"C:\Py\python.exe" "C:\cfg\fleet-hooks\no_game_launch.py"',
        "py /x/fleet-hooks/no_git_stash.py",
        "py C:/cfg/fleet-hooks//no_git_stash.py",
        r'"py" "C:\cfg\fleet-hooks\\no_game_launch.py"',
    ]
    hooks = [{"type": "command", "command": c} for c in [*old, *mine]]
    (cfg / "settings.json").write_text(
        json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": hooks}]}}),
        encoding="utf-8",
    )
    s = setup(cfg, (), "py")
    assert [h["command"] for h in s["hooks"]["PreToolUse"][0]["hooks"]] == mine


@pytest.mark.skipif(PWSH is None, reason="PowerShell 7 is not installed")
@pytest.mark.parametrize(
    "settings, entry_kept",
    [
        ({"hooks": {"PreToolUse": [{"matcher": "Edit"}]}}, {"matcher": "Edit"}),
        (
            {"hooks": {"PreToolUse": [{"matcher": "Edit", "hooks": None}]}},
            {"matcher": "Edit", "hooks": None},
        ),
        ({"hooks": None}, None),
        ({"hooks": {"PreToolUse": None}}, None),
        ({"permissions": None}, None),
        ({"permissions": {"deny": None}}, None),
    ],
)
def test_setup_copes_with_null_or_missing_hooks_and_permissions(tmp_path, settings, entry_kept):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    s = setup(cfg, ("/srv/saves",), "py")
    pre = s["hooks"]["PreToolUse"]
    assert pre[-1]["matcher"] == "Bash|PowerShell" and len(pre[-1]["hooks"]) == 2
    if entry_kept is not None:
        assert pre[0] == entry_kept and len(pre) == 2
    assert s["permissions"]["deny"] == ["Edit(//srv/saves/**)", "Write(//srv/saves/**)"]


@pytest.mark.skipif(PWSH is None, reason="PowerShell 7 is not installed")
def test_setup_keeps_deep_settings_and_non_ascii_text(tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    deep: object = "leaf"
    for _ in range(40):
        deep = {"k": deep}
    extra = {"deep": deep, "note": "caf\u00e9 \u30e1\u30bf\u30d5\u30a1 \U0001f600"}
    (cfg / "settings.json").write_text(json.dumps(extra, ensure_ascii=False), encoding="utf-8")
    s = setup(cfg, (), "py")
    assert s["deep"] == deep and s["note"] == extra["note"]


@pytest.mark.skipif(PWSH is None, reason="PowerShell 7 is not installed")
def test_setup_refuses_a_relative_deny_dir(tmp_path):
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(SETUP), "-ConfigDir", str(tmp_path),
                        "-DenyDir", "games"], capture_output=True, text=True, check=False)  # fmt: skip
    assert r.returncode != 0 and "absolute" in (r.stdout + r.stderr)
