"""The bash that tests spawn: Git Bash on Windows, never System32's WSL launcher.

A bare "bash" given to CreateProcess resolves to C:\\Windows\\System32\\bash.exe (WSL) before PATH, so the tests
used to pass only when pytest was started from Git Bash. `scripts/heavy.py` already knows how to find the right one
(`find_bash` skips System32 and Store stubs); this loads it once for every test. BASH is None when there is none, and
tests skip on that."""

import importlib.util
import shutil
import sys
from pathlib import Path

HEAVY = Path(__file__).resolve().parents[1] / "heavy.py"


def _load_heavy():
    spec = importlib.util.spec_from_file_location("heavy_for_gitbash", HEAVY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def resolve_bash(platform=sys.platform, finder=None):
    """Git Bash's path on Windows (None if absent); plain `bash` from PATH elsewhere."""
    if platform == "win32":
        return (finder or _load_heavy().find_bash)()
    return shutil.which("bash")


BASH = resolve_bash()
