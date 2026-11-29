"""Mutation check: break the code on purpose and confirm a test notices.

    uv run --no-project scripts/mutate.py FILE FROM TO [--pkg DIR] [-- PYTEST ARGS]

Replaces FROM with TO in FILE (FROM must occur exactly once), runs the package's tests,
always restores the file, and prints one verdict:

  CAUGHT    a test failed on an assertion: the tests guard this behaviour
  SURVIVED  every test passed: no test notices this change (a gap)
  INVALID   the mutant broke the code itself (NameError, SyntaxError, a collection error):
            the tests didn't judge the behaviour at all, so this proves nothing
  TIMEOUT   the run exceeded --timeout (default 300 s; an endless loop): the whole process
            tree is killed. Counted as caught, but no assertion failed: look at the mutant.

Exit status: 0 for CAUGHT, 1 for SURVIVED, 2 for INVALID (or a refused run), 3 for TIMEOUT.

While it runs, the original is also kept in FILE.mutate-orig and deleted after the restore. If a
run is hard-killed that file stays, and the next run refuses to start: restore with
`git checkout -- FILE`, then delete FILE.mutate-orig.
"""

import argparse
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

DEFAULT_TIMEOUT = 300  # seconds per test run

# Errors that mean the mutant broke the program, not the behaviour under test.
BROKEN = ("NameError", "SyntaxError", "IndentationError", "ImportError", "ModuleNotFoundError")


def classify(returncode: int, output: str) -> str:
    if returncode == 0:
        return "SURVIVED"
    if returncode != 1:  # 2 interrupted/collection error, 3 internal, 4 usage, 5 no tests
        return "INVALID"
    reasons = re.findall(r"^(?:FAILED|ERROR) \S+ - (\w+)", output, flags=re.MULTILINE)
    if reasons and all(r in BROKEN for r in reasons):
        return "INVALID"
    return "CAUGHT"


def pytest_env() -> dict[str, str]:
    # pytest trims "FAILED test - NameError: ..." to the terminal width ("- Nam..."), and a
    # captured run has a narrow default width. classify() needs the error name intact.
    return {**os.environ, "COLUMNS": "10000"}


def test_command(extra: list[str]) -> list[str]:  # replaced in tests
    return ["uv", "run", "-q", "pytest", "-q", "-p", "no:cacheprovider", "-rfE", *extra]


def kill_tree(proc: subprocess.Popen) -> None:
    """Kill the process and all its descendants (uv -> python -> pytest -> workers)."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)], check=False, capture_output=True
        )
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # the child leads its own session
        except ProcessLookupError:
            pass
    proc.kill()


def run_tree(cmd, cwd, env, timeout: float) -> tuple[int, str] | None:
    """Run cmd; (returncode, output), or None after killing the whole tree on timeout."""
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=os.name != "nt",
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            pass  # a process that will not die must not hang the run; the file is restored anyway
        return None
    except BaseException:  # Ctrl-C: do not leave the tests running
        kill_tree(proc)
        raise
    return proc.returncode, out


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    extra: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1 :]
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("file", type=Path)
    p.add_argument("old")
    p.add_argument("new")
    p.add_argument("--pkg", type=Path, help="package dir to run pytest in (default: guessed)")
    p.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"seconds before the test run is killed with its whole process tree (default {DEFAULT_TIMEOUT})",
    )
    args = p.parse_args(argv)

    # Bytes, not text: text mode translates newlines on Windows, so a "restored" LF file
    # would come back as CRLF. Restoring must give back exactly the original bytes.
    source = args.file.read_bytes()
    old, new = args.old.encode(), args.new.encode()
    count = source.count(old)
    if count != 1:
        print(f"FROM must occur exactly once in {args.file}, found {count}", file=sys.stderr)
        return 2
    pkg = args.pkg or next(
        (d for d in args.file.resolve().parents if (d / "pyproject.toml").exists()), None
    )
    if pkg is None:
        print("no package found: pass --pkg", file=sys.stderr)
        return 2

    # A copy beside the file survives a hard kill (the finally below does not run then).
    backup = args.file.with_name(args.file.name + ".mutate-orig")
    if backup.exists():
        print(
            f"{backup} exists: an earlier run was killed before it restored {args.file}. "
            f"Restore with `git checkout -- {args.file}` (or copy the backup over it), "
            "then delete the backup.",
            file=sys.stderr,
        )
        return 2
    try:
        backup.write_bytes(source)
        # inside the try, so even a partial write is restored
        args.file.write_bytes(source.replace(old, new))
        result = run_tree(test_command(extra), pkg, pytest_env(), args.timeout)
    finally:
        args.file.write_bytes(source)  # always restore, even on Ctrl-C
        backup.unlink(missing_ok=True)  # only after the restore succeeded

    if result is None:
        print(
            f"TIMEOUT: tests still running after {args.timeout:g} s, process tree killed; "
            "counted as caught (an endless loop is noticed), but no assertion failed"
        )
        return 3
    returncode, output = result
    verdict = classify(returncode, output)
    lines = output.strip().splitlines()
    print(f"{verdict}: {lines[-1] if lines else '(no output)'}")
    if verdict != "SURVIVED":
        for line in re.findall(r"^(?:FAILED|ERROR) .*$", output, flags=re.MULTILINE)[:5]:
            print(f"  {line}")
    return {"CAUGHT": 0, "SURVIVED": 1, "INVALID": 2}[verdict]


if __name__ == "__main__":
    sys.exit(main())
