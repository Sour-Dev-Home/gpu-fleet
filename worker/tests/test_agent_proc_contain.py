"""A failed Job Object assignment names the program it was for, not Blender (agent jobs run pwsh, dotnet, claude)."""

import logging
import os
import sys
from pathlib import Path

import pytest
from fleet_worker.agent import proc
from fleet_worker.render import runner


def _denied():
    raise PermissionError(
        5, "Access is denied"
    )  # as for a Microsoft Store app, which sits in its own job


@pytest.mark.parametrize("how", ["to_file", "command"])
def test_a_failed_containment_names_the_program_not_blender(how, monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(runner, "_USE_JOB", True)
    monkeypatch.setattr(runner, "_job_handle", _denied)
    caplog.set_level(logging.WARNING)
    cmd = [sys.executable, "-c", "pass"]
    if how == "to_file":
        proc.run_to_file(cmd, tmp_path, dict(os.environ), 60, tmp_path / "out.log")
    else:
        proc.run_command(cmd, "", tmp_path, dict(os.environ), 60)
    msgs = [r.getMessage() for r in caplog.records if "job object" in r.getMessage()]
    assert msgs, "the failed assignment is still reported"
    assert all("blender" not in m for m in msgs)
    assert Path(sys.executable).name in msgs[0]
