"""scripts/measure-step.ps1 (ADR 0120): samples a command's process tree and the machine by program family, and
passes the command's exit code through. Runs under every PowerShell found."""

import csv
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "measure-step.ps1"
FAMILIES = list(
    json.loads((ROOT / "observability" / "process-families.json").read_text(encoding="utf-8"))[
        "families"
    ]
)
SHELLS = [s for s in (shutil.which("pwsh"), shutil.which("powershell")) if s]
CHILD = shutil.which("pwsh") or shutil.which("powershell")

pytestmark = pytest.mark.skipif(not SHELLS, reason="PowerShell is not installed")


@pytest.fixture(params=SHELLS, ids=lambda s: Path(s).stem.lower())
def shell(request):
    return request.param


def ps_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def run_script(shell, tmp_path, words, pre="", env=None):
    # Called from a script with `&`, as the runbook's command line is typed (a bare `--` after -File is not the same).
    wrapper = tmp_path / "w.ps1"
    wrapper.write_text(
        f"{pre}\n& {ps_quote(SCRIPT)} {' '.join(words)}\nexit $LASTEXITCODE\n", encoding="utf-8"
    )
    cmd = [
        shell,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(wrapper),
    ]
    return subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=120, env=env)


def measure(shell, tmp_path, code, extra=(), script=None, pre="", env=None):
    # The child holds 150 MB for ~3 s, so a 1 s sampler sees it at least twice.
    script = script or (
        f"$a = [byte[]]::new(150MB); Start-Sleep -Seconds 3; Write-Output child-output; exit {code}"
    )
    words = [
        "-IntervalSeconds",
        "1",
        "-OutDir",
        ps_quote(tmp_path),
        *extra,
        "--",
        ps_quote(CHILD),
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        ps_quote(script),
    ]
    return run_script(shell, tmp_path, words, pre, env)


def rows_of(tmp_path):
    (f,) = tmp_path.glob("*.csv")
    return list(csv.DictReader(f.open(encoding="utf-8-sig")))


def test_it_writes_a_csv_reports_the_peak_and_passes_the_exit_code(shell, tmp_path):
    r = measure(shell, tmp_path, 0, ["-Label", "'my run!'"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "child-output" in r.stdout  # the command's output passes through
    files = list(tmp_path.glob("*.csv"))
    assert len(files) == 1 and files[0].name.startswith(
        "my_run_-"
    )  # label, made file-safe, then the timestamp
    rows = list(csv.DictReader(files[0].open(encoding="utf-8-sig")))
    assert len(rows) >= 2
    assert list(rows[0]) == [
        "timestamp",
        "tree_private_mb",
        "available_mb",
        "process_count",
        "cpu_busy_pct",
        *[f"{f}_mb" for f in FAMILIES],
        "other_mb",
    ]
    assert max(float(x["tree_private_mb"]) for x in rows) > 100
    assert all(float(x["available_mb"]) > 0 for x in rows)
    # machine-wide by family: the pwsh child is in the shell family while it runs, and other holds the rest
    assert max(float(x["shell_mb"]) for x in rows) > 100
    assert max(float(x["other_mb"]) for x in rows) > 0
    summary = [ln for ln in r.stdout.splitlines() if ln.startswith("measure-step:")]
    assert len(summary) == 1 and "exit code 0" in summary[0]
    assert "peak tree 0 MB" not in summary[0]


def test_a_failing_command_exit_code_is_the_scripts_exit_code(shell, tmp_path):
    r = measure(shell, tmp_path, 7)
    assert r.returncode == 7, r.stdout + r.stderr
    assert "exit code 7" in r.stdout


def test_no_command_is_an_error(shell, tmp_path):
    r = run_script(shell, tmp_path, ["-OutDir", ps_quote(tmp_path)])
    assert r.returncode != 0


GRANDCHILD = "$a = [byte[]]::new(300MB); Start-Sleep -Seconds 4"


def test_the_peak_includes_a_grandchild(shell, tmp_path):
    # the started pwsh itself is small; the 300 MB sits two levels down the tree
    script = f"& {ps_quote(CHILD)} -NoProfile -NonInteractive -Command {ps_quote(GRANDCHILD)}"
    r = measure(shell, tmp_path, 0, script=script)
    assert r.returncode == 0, r.stdout + r.stderr
    assert max(float(x["tree_private_mb"]) for x in rows_of(tmp_path)) > 250


def test_an_orphan_still_counts_after_its_parent_exits(shell, tmp_path):
    # the child starts a grandchild that outlives it (as MSBuild nodes and VBCSCompiler do); the sampler's last
    # row is taken after the child has exited and must still hold the grandchild's memory
    script = (
        f"Start-Process {ps_quote(CHILD)} -ArgumentList '-NoProfile','-Command',"
        f"{ps_quote('$a = [byte[]]::new(300MB); Start-Sleep -Seconds 8')} -WindowStyle Hidden; "
        "Start-Sleep -Seconds 4"
    )
    r = measure(shell, tmp_path, 0, script=script)
    assert r.returncode == 0, r.stdout + r.stderr
    assert float(rows_of(tmp_path)[-1]["tree_private_mb"]) > 250


def test_numbers_in_the_csv_are_invariant_under_a_comma_decimal_culture(shell, tmp_path):
    pre = "[System.Threading.Thread]::CurrentThread.CurrentCulture = [cultureinfo]'de-DE'"
    r = measure(shell, tmp_path, 0, pre=pre)
    assert r.returncode == 0, r.stdout + r.stderr
    (f,) = tmp_path.glob("*.csv")
    text = f.read_text(encoding="utf-8-sig")
    for row in list(csv.DictReader(text.splitlines())):
        for k, v in row.items():
            if k != "timestamp":
                float(v)  # "12,5" would raise
    assert len(text.splitlines()[0].split(",")) == len(text.splitlines()[1].split(","))


def fake_bash(tmp_path, *parts):
    d = tmp_path.joinpath(*parts)
    d.mkdir(parents=True)
    shutil.copy(Path(r"C:\Windows\System32\cmd.exe"), d / "bash.exe")
    return d


@pytest.mark.parametrize("parts", [("Windows", "system32"), ("Users", "x", "WindowsApps")])
def test_wsl_bash_is_refused(shell, tmp_path, parts):
    d = fake_bash(tmp_path, *parts)
    out = tmp_path / "out"
    words = ["-OutDir", ps_quote(out), "--", "bash", "-c", ps_quote("exit 0")]
    r = run_script(shell, tmp_path, words, pre=f"$env:PATH = {ps_quote(d)} + ';' + $env:PATH")
    assert r.returncode != 0
    assert "Git" in r.stdout + r.stderr and "WSL" in r.stdout + r.stderr
    assert not out.exists() or not list(out.glob("*.csv"))  # nothing was started or measured


def test_a_sampling_error_skips_the_sample_and_not_the_command(shell, tmp_path):
    env = {**os.environ, "MEASURE_STEP_TEST_FAIL_SAMPLES": "2"}
    r = measure(shell, tmp_path, 5, env=env)
    assert r.returncode == 5, r.stdout + r.stderr
    assert "child-output" in r.stdout
    summary = next(ln for ln in r.stdout.splitlines() if ln.startswith("measure-step:"))
    assert "skipped 2 samples" in summary
