"""scripts/hooks/heavy_guard.py (ADR 0122): the PreToolUse hook that denies heavy commands outside the gate."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "scripts" / "hooks" / "heavy_guard.py"


def run_hook(stdin, tool="Bash", raw=False, cwd=None):
    body = {"tool_name": tool, "tool_input": {"command": stdin}}
    if cwd is not None:
        body["cwd"] = str(cwd)
    payload = stdin if raw else json.dumps(body)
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


def fake_repo(base, name, marker, git_file=False):
    repo = base / name
    (repo / "scripts").mkdir(parents=True)
    if git_file:
        (repo / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
    else:
        (repo / ".git").mkdir()
    m = repo / marker
    m.parent.mkdir(parents=True, exist_ok=True)
    m.write_text("x", encoding="utf-8")
    return repo


def reason_of(r):
    return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"]


def suggested(reason):
    return (
        "mod-check-full"
        if "mod-check-full" in reason
        else "check-full"
        if "check-full" in reason
        else None
    )


def test_check_sh_in_mod_repo_suggests_mod_check_full(tmp_path):
    repo = fake_repo(tmp_path, "mod", "Metaphor.slnx", git_file=True)
    r = run_hook("scripts/check.sh full", cwd=repo / "scripts")
    assert denied(r) and suggested(reason_of(r)) == "mod-check-full"


def test_check_sh_in_fleet_repo_suggests_check_full(tmp_path):
    repo = fake_repo(tmp_path, "fleet", "observability/step-costs.json")
    r = run_hook("scripts/check.sh full", cwd=repo)
    assert denied(r) and suggested(reason_of(r)) == "check-full"


def test_cd_into_mod_repo_from_elsewhere_suggests_mod_check_full(tmp_path):
    mod = fake_repo(tmp_path, "mod", "Metaphor.slnx")
    other = fake_repo(tmp_path, "fleet", "observability/step-costs.json")
    r = run_hook(f'cd "{mod.as_posix()}" && scripts/check.sh full', cwd=other)
    assert denied(r) and suggested(reason_of(r)) == "mod-check-full"


def test_cd_relative_into_fleet_repo_suggests_check_full(tmp_path):
    fake_repo(tmp_path, "fleet", "observability/step-costs.json")
    mod = fake_repo(tmp_path, "mod", "Metaphor.slnx")
    r = run_hook("cd ../fleet && scripts/check.sh full", cwd=mod)
    assert denied(r) and suggested(reason_of(r)) == "check-full"


FLEET_MARKER = "observability/step-costs.json"


def test_git_file_worktree_of_fleet_suggests_check_full(tmp_path):
    repo = fake_repo(tmp_path, "fleet-wt", FLEET_MARKER, git_file=True)
    r = run_hook("scripts/check.sh full", cwd=repo / "scripts")
    assert denied(r) and suggested(reason_of(r)) == "check-full"


def test_cd_absolute_into_fleet_from_mod_suggests_check_full(tmp_path):
    mod = fake_repo(tmp_path, "mod", "Metaphor.slnx")
    fleet = fake_repo(tmp_path, "fleet", FLEET_MARKER)
    r = run_hook(f'cd "{fleet.as_posix()}" && scripts/check.sh full', cwd=mod)
    assert denied(r) and suggested(reason_of(r)) == "check-full"


def test_deep_cwd_in_fleet_suggests_check_full(tmp_path):
    fleet = fake_repo(tmp_path, "fleet", FLEET_MARKER)
    deep = fleet / "a" / "b" / "c" / "d"
    deep.mkdir(parents=True)
    r = run_hook("scripts/check.sh full", cwd=deep)
    assert denied(r) and suggested(reason_of(r)) == "check-full"


def test_nested_dir_without_git_uses_parent_repo(tmp_path):
    fleet = fake_repo(tmp_path, "fleet", FLEET_MARKER)
    nested = fleet / "x" / "y"
    nested.mkdir(parents=True)
    r = run_hook("scripts/check.sh full", cwd=nested)
    assert denied(r) and suggested(reason_of(r)) == "check-full"


@pytest.mark.parametrize(
    "target",
    ["$X", "~", "`x`", "-", "nope", "//host/share/x", "\\\\host\\share\\x"],
)
def test_unresolvable_cd_target_falls_back_to_mod_check_full(tmp_path, target):
    fleet = fake_repo(tmp_path, "fleet", FLEET_MARKER)
    for literal in ("$X", "~", "`x`"):  # real dirs, so only the character check can reject them
        (fleet / literal).mkdir(exist_ok=True)
    r = run_hook(f"cd {target} && scripts/check.sh full", cwd=fleet)
    assert denied(r) and suggested(reason_of(r)) == "mod-check-full"


@pytest.mark.parametrize("second", ["cd sub", "Set-Location sub", "Push-Location sub", "pushd sub"])
def test_second_cd_falls_back_to_mod_check_full(tmp_path, second):
    fleet = fake_repo(tmp_path, "fleet", FLEET_MARKER)
    (fleet / "sub").mkdir()
    r = run_hook(f"cd . && {second} && scripts/check.sh full", cwd=fleet)
    assert denied(r) and suggested(reason_of(r)) == "mod-check-full"


@pytest.mark.parametrize("cd", ["cd", "set-location", "push-location", "pushd"])
def test_unwrap_treats_every_cd_alias_as_no_program(cd):
    import importlib.util

    spec = importlib.util.spec_from_file_location("heavy_guard_mod", HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.unwrap([cd, "somewhere"], {}, 0) == (None, None)


@pytest.mark.parametrize("case", ["no_cwd", "no_git", "no_marker"])
def test_unknown_repo_suggests_mod_check_full(tmp_path, case):
    cwd = None
    if case == "no_git":
        (tmp_path / "plain").mkdir()
        cwd = tmp_path / "plain"
    if case == "no_marker":
        repo = tmp_path / "bare"
        (repo / ".git").mkdir(parents=True)
        cwd = repo
    r = run_hook("scripts/check.sh full", cwd=cwd)
    assert denied(r) and suggested(reason_of(r)) == "mod-check-full"
