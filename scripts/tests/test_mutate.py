import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mutate
import pytest
from mutate import classify, pytest_env

LOOP_FOREVER = "def f():\n    return 1\n"


def _package(tmp_path):
    """A tiny package whose 'test run' is a python one-liner: it calls mod.f() once."""
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")
    mod = tmp_path / "mod.py"
    mod.write_bytes(LOOP_FOREVER.encode())
    return mod


def _use_command(monkeypatch, code):
    monkeypatch.setattr(mutate, "test_command", lambda extra: [sys.executable, "-c", code])


def test_a_mutant_that_loops_forever_is_a_timeout_counted_as_caught(tmp_path, monkeypatch, capsys):
    mod = _package(tmp_path)
    _use_command(monkeypatch, "import mod; mod.f()")
    rc = mutate.main([str(mod), "return 1", "while True: pass", "--timeout", "2"])
    out = capsys.readouterr().out
    assert rc == 3 and out.startswith("TIMEOUT")  # its own status: not CAUGHT (0), not an assertion
    assert "counted as caught" in out.lower()
    assert mod.read_bytes() == LOOP_FOREVER.encode()  # restored
    assert not (tmp_path / "mod.py.mutate-orig").exists()


def test_the_original_is_kept_beside_the_file_during_the_run(tmp_path, monkeypatch):
    mod = _package(tmp_path)
    code = "import os, sys; sys.exit(0 if os.path.exists('mod.py.mutate-orig') else 1)"
    _use_command(monkeypatch, code)
    assert mutate.main([str(mod), "return 1", "return 2"]) == 1  # the run passed: SURVIVED
    assert not (tmp_path / "mod.py.mutate-orig").exists()  # deleted after restoring


def test_a_leftover_original_refuses_the_run_and_says_how_to_restore(tmp_path, monkeypatch, capsys):
    # A hard kill (power loss, taskkill) skips the finally: the mutant would stay in the file.
    mod = _package(tmp_path)
    (tmp_path / "mod.py.mutate-orig").write_bytes(b"left over")
    monkeypatch.setattr(mutate, "run_tree", lambda *a, **k: pytest.fail("tests were run"))
    assert mutate.main([str(mod), "return 1", "return 2"]) == 2
    assert "git checkout -- " in capsys.readouterr().err
    assert mod.read_bytes() == LOOP_FOREVER.encode()  # untouched


def test_a_process_that_will_not_die_does_not_hang_the_run(monkeypatch):
    calls = []

    class Stuck:
        pid = 0

        def communicate(self, timeout=None):
            calls.append(timeout)
            raise subprocess.TimeoutExpired("x", timeout)

        def kill(self):
            pass

    monkeypatch.setattr(mutate.subprocess, "Popen", lambda *a, **k: Stuck())
    monkeypatch.setattr(mutate, "kill_tree", lambda proc: None)
    assert mutate.run_tree(["x"], None, {}, timeout=1) is None
    assert calls == [1, 10]


def test_the_default_timeout_is_300_seconds():
    assert mutate.DEFAULT_TIMEOUT == 300


def test_a_timeout_kills_the_whole_process_tree(tmp_path):
    beat = tmp_path / "beat"
    grandchild = (
        f"import time, pathlib\n"
        f"while True:\n"
        f"    pathlib.Path({str(beat)!r}).write_text(str(time.time()))\n"
        f"    time.sleep(0.05)\n"
    )
    child = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}])\n"
        "time.sleep(600)\n"
    )
    result = mutate.run_tree([sys.executable, "-c", child], tmp_path, {**os.environ}, timeout=2)
    assert result is None  # timed out
    stamp = beat.read_text()
    time.sleep(0.5)
    assert beat.read_text() == stamp, "the grandchild is still running"


def test_the_file_is_restored_on_keyboard_interrupt(tmp_path, monkeypatch):
    mod = _package(tmp_path)

    def interrupted(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(mutate, "run_tree", interrupted)
    with pytest.raises(KeyboardInterrupt):
        mutate.main([str(mod), "return 1", "return 2"])
    assert mod.read_bytes() == LOOP_FOREVER.encode()


def test_all_tests_passing_means_the_mutant_survived():
    assert classify(0, "5 passed in 0.1s") == "SURVIVED"


def test_an_assertion_failure_means_caught():
    out = "FAILED tests/test_x.py::test_a - assert 30.0 < 2.0\n1 failed, 4 passed"
    assert classify(1, out) == "CAUGHT"


def test_a_name_error_is_invalid_not_caught():
    # The mutant from 2026-11-25: `import time` placed after its use.
    out = "FAILED tests/test_cli.py::test_sigterm - NameError: name 'time' is not defined\n"
    assert classify(1, out) == "INVALID"


def test_mixed_reasons_count_as_caught():
    out = (
        "FAILED tests/a.py::t1 - NameError: x\n"
        "FAILED tests/a.py::t2 - AssertionError: assert 1 == 2\n"
    )
    assert classify(1, out) == "CAUGHT"


def test_collection_errors_are_invalid():
    assert classify(2, "ERROR tests/a.py - SyntaxError: invalid syntax") == "INVALID"


def test_pytest_runs_wide_enough_to_show_the_error_name():
    # Regression, 2026-11-25: a narrow captured terminal trimmed "NameError" to "Nam...",
    # and an invalid mutant was graded CAUGHT.
    assert int(pytest_env()["COLUMNS"]) >= 1000
