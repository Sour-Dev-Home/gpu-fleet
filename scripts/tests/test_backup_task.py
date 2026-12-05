"""scripts/backup-review-task.ps1 (ADR 0060): the weekly Scheduled Task's XML. -PrintXml builds it without touching
Task Scheduler, so this runs anywhere PowerShell does. (The PC-worker autostart branch's XML builder was not on main
when this was written, so this one is its own; merge the two builders when both exist.)"""

import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "backup-review-task.ps1"
PWSH = shutil.which("pwsh") or shutil.which("powershell")
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}

pytestmark = pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")


def run(*args):
    return subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-File", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def task_xml(data="D:/footage", *extra):
    p = run("-PrintXml", "-Data", data, *extra)
    assert p.returncode == 0, p.stderr
    return ET.fromstring(p.stdout.strip().lstrip("\ufeff"))


def test_weekly_trigger_that_catches_up_after_a_missed_run():
    x = task_xml()
    trigger = x.find(".//t:CalendarTrigger", NS)
    assert trigger.find("t:ScheduleByWeek/t:WeeksInterval", NS).text == "1"
    assert trigger.find("t:ScheduleByWeek/t:DaysOfWeek/t:Sunday", NS) is not None
    assert (
        x.find(".//t:Settings/t:StartWhenAvailable", NS).text == "true"
    )  # the PC is not always on at 03:00
    assert x.find(".//t:Settings/t:RunOnlyIfNetworkAvailable", NS).text == "true"
    assert x.find(".//t:Settings/t:MultipleInstancesPolicy", NS).text == "IgnoreNew"
    assert x.find(".//t:Settings/t:DisallowStartIfOnBatteries", NS).text == "false"
    assert x.find(".//t:Settings/t:ExecutionTimeLimit", NS).text == "PT2H"


def test_runs_as_the_signed_in_user_without_elevation():
    # The vault is the user's; an elevated or SYSTEM task could not read it.
    p = task_xml().find(".//t:Principal", NS)
    assert p.find("t:LogonType", NS).text == "InteractiveToken"
    assert p.find("t:RunLevel", NS).text == "LeastPrivilege"


def test_the_action_runs_the_script_for_both_targets_by_file_and_holds_no_secret():
    action = task_xml("D:/footage").find(".//t:Exec", NS)
    args = action.find("t:Arguments", NS).text
    assert "-File" in args and "backup-review.ps1" in args
    assert "-Target all" in args and "-Data" in args and "D:/footage" in args
    assert "-Command" not in args and "RESTIC_PASSWORD" not in args
    assert (
        action.find("t:Command", NS)
        .text.lower()
        .endswith(("pwsh.exe", "pwsh", "powershell.exe", "powershell"))
    )


def test_paths_with_xml_special_characters_stay_well_formed():
    action = task_xml('D:/Q&A <raw> "cuts"').find(".//t:Exec/t:Arguments", NS)
    assert 'Q&A <raw> "cuts"' in action.text


def test_day_and_time_can_be_chosen():
    x = task_xml("D:/f", "-Day", "Friday", "-At", "21:30")
    assert x.find(".//t:DaysOfWeek/t:Friday", NS) is not None
    assert x.find(".//t:StartBoundary", NS).text.endswith("T21:30:00")


def test_a_bad_time_is_refused():
    p = run("-PrintXml", "-Data", "D:/f", "-At", "25:99")
    assert p.returncode != 0


def test_install_needs_a_data_folder():
    p = run("-Install")
    assert p.returncode == 2
    assert "-Data" in p.stderr + p.stdout


def test_both_task_scripts_use_the_one_shared_xml_builder():
    root = Path(__file__).resolve().parents[1]
    shared = (root / "ScheduledTaskXml.psm1").read_text(encoding="utf-8")
    assert "function New-FleetTaskXml" in shared
    for name in ("backup-review-task.ps1", "PcWorker.psm1"):
        text = (root / name).read_text(encoding="utf-8")
        assert "ScheduledTaskXml.psm1" in text and "New-FleetTaskXml" in text, name
        assert "<Task version" not in text and "SecurityElement" not in text, (
            f"{name} has its own XML template"
        )
