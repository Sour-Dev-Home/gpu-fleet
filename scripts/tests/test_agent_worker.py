"""scripts/agent-worker (ADR 0117): the PreToolUse guards a headless agent gets on a worker, checked case by case
from their data files, and the setup script that registers them in a project's Claude config folder."""

import json
import shutil
import subprocess
import sys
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
    return [pytest.param(want, cmd, id=f"{want}:{cmd[:40]}") for want, cmd in
            json.loads((HOOKS / name).read_text(encoding="utf-8"))]  # fmt: skip


@pytest.mark.parametrize("want, command", cases("no_game_launch.cases.json"))
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_the_game_launch_guard(want, command, tool):
    assert decide("no_game_launch.py", tool, command) == want


@pytest.mark.parametrize("want, command", cases("no_git_stash.cases.json"))
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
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
def test_setup_refuses_a_relative_deny_dir(tmp_path):
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(SETUP), "-ConfigDir", str(tmp_path),
                        "-DenyDir", "games"], capture_output=True, text=True, check=False)  # fmt: skip
    assert r.returncode != 0 and "absolute" in (r.stdout + r.stderr)
