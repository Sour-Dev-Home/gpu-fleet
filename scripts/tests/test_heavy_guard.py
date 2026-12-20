"""scripts/hooks/heavy_guard.py (ADR 0122): the PreToolUse hook that denies heavy commands outside the gate."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "scripts" / "hooks" / "heavy_guard.py"


def run_hook(stdin, tool="Bash", raw=False):
    payload = stdin if raw else json.dumps({"tool_name": tool, "tool_input": {"command": stdin}})
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=payload,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def denied(r):
    if r.returncode != 0 or not r.stdout.strip():
        return False
    out = json.loads(r.stdout)["hookSpecificOutput"]
    return out["hookEventName"] == "PreToolUse" and out["permissionDecision"] == "deny"


DENY = [
    ("Bash", "dotnet build Metaphor.slnx"),
    ("Bash", "cd x && dotnet test"),
    ("Bash", "bash scripts/check.sh full"),
    ("PowerShell", "dotnet build Metaphor.slnx"),
    ("Bash", "scripts/check.sh"),
    ("Bash", "./scripts/check.sh quick"),
    ("Bash", "cd /d && git status && dotnet restore"),
    ("Bash", "FOO=1 dotnet test --no-build"),
    ("Bash", 'pwsh -NoProfile -Command "dotnet build"'),
    ("PowerShell", "& dotnet.exe build x.slnx"),
    ("PowerShell", "cd C:\\x; dotnet test"),
    ("Bash", "dotnet build x.slnx | tail -5"),
    ("Bash", "scripts/heavy dotnet -- dotnet build && dotnet test"),
    ("Bash", "echo hi; bash scripts/check.sh"),
    ("Bash", "bash -c 'cd x && dotnet build'"),
    ("PowerShell", 'pwsh -NoProfile -Command "Set-Location x; dotnet test"'),
    ("Bash", "(cd x && dotnet build)"),
    ("Bash", "{ cd x; dotnet build; }"),
    ("Bash", "timeout 600 dotnet test"),
    ("Bash", "timeout -k 5 10m dotnet test"),
    ("Bash", "env FOO=1 dotnet build"),
    ("Bash", "if true; then dotnet build; fi"),
    ("Bash", "for f in a; do dotnet test; done"),
    ("PowerShell", "& 'C:\\Program Files\\dotnet\\dotnet.exe' build"),
    ("Bash", '"/c/Program Files/dotnet/dotnet.exe" build'),
]

ALLOW = [
    ("Bash", "scripts/heavy dotnet -- dotnet build"),
    ("PowerShell", "pwsh scripts/heavy.ps1 dotnet -- dotnet test"),
    ("Bash", 'grep -n "dotnet build" file'),
    ("Bash", "git log --grep=check.sh"),
    ("Bash", "echo dotnet build"),
    ("Bash", "dotnet --version"),
    ("Bash", "dotnet build-server shutdown"),
    ("Bash", "cat scripts/check.sh"),
    ("Edit", "dotnet build Metaphor.slnx"),
    ("Bash", "cd x && scripts/heavy check-full -- bash scripts/check.sh full"),
    ("Bash", "python scripts/heavy.py dotnet -- dotnet build"),
    ("Bash", "./scripts/heavy dotnet -- dotnet build 2>&1 | tail -5"),
    ("PowerShell", "& .\\scripts\\heavy.ps1 dotnet -- dotnet build"),
    ("Bash", 'git commit -m "fix dotnet build; run check.sh"'),
    ("Bash", "dotnet new console"),
    ("Bash", "git commit -F - <<'EOF'\nnote: dotnet build is slow\ndotnet test too\nEOF"),
    ("Bash", ""),
    ("Bash", "uv run --project worker pytest"),
    ("Bash", 'git commit -m "dotnet build fix"'),
    ("Bash", "npx vitest"),
    ("Bash", 'grep -n "dotnet build" f'),
    ("Bash", "bash -c 'echo dotnet build'"),
    ("Bash", "timeout 600 scripts/heavy dotnet -- dotnet build"),
]


@pytest.mark.parametrize(("tool", "cmd"), DENY, ids=[c for _, c in DENY])
def test_denies(tool, cmd):
    assert denied(run_hook(cmd, tool)), cmd


@pytest.mark.parametrize(("tool", "cmd"), ALLOW, ids=[c or "empty" for _, c in ALLOW])
def test_allows(tool, cmd):
    r = run_hook(cmd, tool)
    assert (r.returncode, r.stdout.strip()) == (0, ""), cmd


def test_deny_reason_says_how_to_wrap():
    out = json.loads(run_hook("dotnet build Metaphor.slnx").stdout)["hookSpecificOutput"]
    reason = out["permissionDecisionReason"]
    assert "heavy" in reason and "dotnet" in reason and "--" in reason
    assert str(ROOT / "scripts" / "heavy").replace("\\", "/") in reason.replace("\\", "/")
    assert "background" in reason


def test_check_sh_reason_names_its_step():
    reason = json.loads(run_hook("bash scripts/check.sh full").stdout)["hookSpecificOutput"]
    assert "check-full" in reason["permissionDecisionReason"]


@pytest.mark.parametrize(
    "payload", ["not json", "[]", '{"tool_name": "Bash"}', '{"tool_name":"Bash","tool_input":5}']
)
def test_fails_open_on_bad_input(payload):
    r = run_hook(payload, raw=True)
    assert (r.returncode, r.stdout.strip()) == (0, "")


def test_fails_open_when_costs_file_is_missing(tmp_path):
    hook = tmp_path / "scripts" / "hooks" / "heavy_guard.py"
    hook.parent.mkdir(parents=True)
    hook.write_text(HOOK.read_text(encoding="utf-8"), encoding="utf-8")
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "dotnet build"}})
    r = subprocess.run(
        [sys.executable, str(hook)],
        input=payload,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert (r.returncode, r.stdout.strip()) == (0, "")
    assert r.stderr.strip().count("\n") == 0 and "heavy_guard" in r.stderr
