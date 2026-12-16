"""Swapping a finished file in, while another program holds the old one (a scanner or the indexer on Windows)."""

import os
import re
import sys
import threading
import time
from pathlib import Path

import fleet_review
import pytest
from fleet_review import files, listen


@pytest.fixture
def two(tmp_path):
    new, old = tmp_path / "new", tmp_path / "old"
    new.write_text("new", encoding="utf-8")
    old.write_text("old", encoding="utf-8")
    return new, old


def refuse(monkeypatch, times, error=PermissionError):
    real, calls, naps = os.replace, [], []

    def replace(src, dst):
        calls.append(1)
        if len(calls) <= times:
            raise error("held")
        real(src, dst)

    monkeypatch.setattr(files.os, "replace", replace)
    monkeypatch.setattr(files.time, "sleep", naps.append)
    return calls, naps


def test_a_short_hold_is_outlasted(two, monkeypatch):
    calls, naps = refuse(monkeypatch, 4)
    files.replace(*two)
    assert two[1].read_text(encoding="utf-8") == "new" and not two[0].exists()
    assert (
        len(calls) == 5 and 0.5 <= sum(naps) <= 1.5
    )  # long enough to help, short enough to wait for


def test_a_hold_that_stays_is_an_error_and_keeps_the_old_file(two, monkeypatch):
    calls, _ = refuse(monkeypatch, 99)
    with pytest.raises(PermissionError):
        files.replace(*two)
    assert len(calls) == 5 and two[1].read_text(encoding="utf-8") == "old"


def test_another_error_is_not_retried(two, monkeypatch):
    calls, naps = refuse(monkeypatch, 99, FileNotFoundError)
    with pytest.raises(FileNotFoundError):
        files.replace(*two)
    assert len(calls) == 1 and naps == []


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace an open file")
def test_a_save_outlasts_a_real_hold(tmp_path):
    path = tmp_path / "doc.json"
    path.write_text("{}", encoding="utf-8")
    held = threading.Event()

    def hold():
        with path.open(encoding="utf-8"):
            held.set()
            time.sleep(0.25)

    t = threading.Thread(target=hold)
    t.start()
    held.wait()
    listen.write_json_atomic(path, {"a": 1})
    t.join()
    assert listen._read_json(path) == {"a": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["doc.json"]


def test_every_swap_in_the_app_goes_through_it():
    """A bare os.replace works on every developer's Linux and fails now and then on the reviewer's Windows."""
    bare = re.compile(r"os\.(replace|rename)\(|\b(tmp|aside|keep|failed)\.(replace|rename)\(")
    found = [
        f"{p.name}:{n}"
        for p in Path(fleet_review.__file__).parent.glob("*.py")
        if p.name != "files.py"
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if bare.search(line)
    ]
    assert found == []
