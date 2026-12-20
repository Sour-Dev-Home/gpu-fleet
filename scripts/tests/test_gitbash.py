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


BARE = re.compile(r"""\[\s*["'](?:bash|sh)["']|which\(\s*["'](?:bash|sh)["']""")
EXEMPT = re.compile(r"#\s*bare-ok:\s*data\s*$")


def is_offender(line: str) -> bool:
    return bool(BARE.search(line)) and not EXEMPT.search(line)


def test_a_trailing_marker_exempts_a_line_but_the_words_in_a_string_do_not():
    assert not is_offender('cmd = ["bash", "-c", "true"]  # bare-ok: data')
    assert is_offender('subprocess.run(["bash", "-c", "# bare-ok: data"])')
    assert is_offender('subprocess.run(["bash", "-c", "bare-ok"])')
    assert is_offender('subprocess.run(["bash"])  # bare-ok: data, really')


def test_no_test_spawns_a_bare_bash():
    """Guard for the CI failure of 2026-12-20: a bare "bash" is WSL's on a Windows runner. Use gitbash.BASH.

    A textual, best-effort check, one line at a time, of `["bash"...]`, `["sh"...]` and `which("bash")`. It cannot
    see argvs that are built up (`cmd = [name, ...]`), `shell=True` strings, or an argv split over several lines.
    A line of data that merely contains such a list opts out with a trailing `# bare-ok: data` comment."""
    here = Path(__file__).parent
    offenders = [
        f"{p.name}:{n}"
        for p in sorted(here.glob("*.py"))
        if p.name not in ("gitbash.py", "test_gitbash.py")
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if is_offender(line)
    ]
    assert offenders == []


def test_the_module_level_bash_is_never_system32():
    assert gitbash.BASH is None or "system32" not in gitbash.BASH.replace("\\", "/").lower()
