"""The shared bash finder for tests: Windows gets Git Bash from the finder, never a bare `bash` (WSL)."""

import re
from pathlib import Path

import gitbash


def test_windows_uses_the_finder_not_a_bare_bash():
    assert gitbash.resolve_bash("win32", lambda: r"C:\Git\bin\bash.exe") == r"C:\Git\bin\bash.exe"


def test_windows_without_git_bash_is_none_so_tests_skip():
    assert gitbash.resolve_bash("win32", lambda: None) is None


def test_elsewhere_is_the_path_lookup(monkeypatch):
    monkeypatch.setattr(gitbash.shutil, "which", lambda name: "/usr/bin/" + name)
    assert gitbash.resolve_bash("linux", lambda: "wrong") == "/usr/bin/bash"


def test_no_test_spawns_a_bare_bash():
    # Guard for the CI failure of 2026-12-20: a bare "bash" is WSL's on a Windows runner. Use gitbash.BASH.
    here = Path(__file__).parent
    bare = re.compile(r"""\[\s*["'](?:bash|sh)["']|which\(\s*["'](?:bash|sh)["']""")
    offenders = [
        f"{p.name}:{n}"
        for p in sorted(here.glob("*.py"))
        if p.name not in ("gitbash.py", "test_gitbash.py")
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if bare.search(line) and "bare-ok" not in line
    ]
    assert offenders == []


def test_the_module_level_bash_is_never_system32():
    assert gitbash.BASH is None or "system32" not in gitbash.BASH.replace("\\", "/").lower()
