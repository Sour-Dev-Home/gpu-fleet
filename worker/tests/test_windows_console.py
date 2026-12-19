"""Ctrl+C in the contributor's Fleet window, with real console events (ADR 0044; found in the Windows Sandbox drill).

start.ps1 reads the worker's output in a window both processes share. A Ctrl+C there reaches every process on the
console. Two things must hold, and only a real console shows either:
- the idle worker notices the first Ctrl+C within a second (Stopper.sleep), not after its backoff wait ends;
- PowerShell keeps showing the worker's lines (Register-FleetCtrlHandler), so "finishing the shot" and the second
  Ctrl+C's exit-now both happen in view.
Each case runs in its own hidden console: a helper there starts the harness, then sends the events to that console.
"""

import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[2] / "installer" / "windows" / "FleetInstaller.psm1"
SHELLS = [s for s in (shutil.which("powershell"), shutil.which("pwsh")) if s]
pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not SHELLS, reason="needs a Windows console and PowerShell"
)

WORKER = textwrap.dedent(
    """
    import sys, time
    from fleet_worker.cli import Stopper
    s = Stopper()
    s.install()
    print(f"ready at {time.monotonic():.3f}", flush=True)
    s.sleep(20)  # idle: the worker's backoff wait between empty polls
    # time.monotonic() is one system-wide clock on Windows, so the sender's "send C at" line is comparable.
    print(f"stopping at {time.monotonic():.3f}", flush=True)
    time.sleep(6)  # "the shot in hand": a second Ctrl+C now exits at once (130)
    print("finished the shot", flush=True)
    """
)

HARNESS = textwrap.dedent(
    """
    param([string]$Python, [string]$Worker, [string]$Module, [string]$Log)
    $ErrorActionPreference = 'Stop'
    Import-Module $Module -Force
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Python
    $psi.Arguments = "-u `"$Worker`""
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $w = [System.Diagnostics.Process]::Start($psi)
    [void](Register-FleetCtrlHandler)
    try {
        while ($null -ne ($l = $w.StandardOutput.ReadLine())) { Add-Content -LiteralPath $Log -Value "shown: $l" }
        Add-Content -LiteralPath $Log -Value 'read loop ended'
    } finally {
        $w.WaitForExit()
        Add-Content -LiteralPath $Log -Value ("exit " + $w.ExitCode)
    }
    """
)

SENDER = textwrap.dedent(
    """
    import ctypes, signal, subprocess, sys, time
    log, events, argv = sys.argv[1], sys.argv[2], sys.argv[3:]
    k = ctypes.windll.kernel32
    # A runner started in its own process group passes "ignore Ctrl+C" down to every child: clear it for the
    # harness and its worker, as a window opened from the Start menu has it.
    k.SetConsoleCtrlHandler(None, False)
    p = subprocess.Popen(argv)
    k.SetConsoleCtrlHandler(None, True)  # this helper ignores Ctrl+C; the harness was started before, unaffected
    signal.signal(signal.SIGBREAK, signal.SIG_IGN)  # and Ctrl+Break, which it sends too
    # Wait for the harness to show the worker's first line: by then the handler is registered (a cold Add-Type
    # on 5.1 can take seconds). Then a moment more, so the worker is in its idle wait.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            if "shown: ready" in open(log).read():
                break
        except FileNotFoundError:
            pass
        time.sleep(0.2)
    time.sleep(1)
    for ev in events.split(","):
        with open(log, "a") as f:
            f.write(f"send {ev} at {time.monotonic():.3f}\\n")
        k.GenerateConsoleCtrlEvent(0 if ev == "C" else 1, 0)
        time.sleep(1.5)
    try:
        p.wait(timeout=40)
    except subprocess.TimeoutExpired:
        p.kill()
        with open(log, "a") as f:
            f.write("harness hung\\n")
    """
)


def run_case(tmp_path: Path, shell: str, events: str) -> list[str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    for name, text in (("worker.py", WORKER), ("harness.ps1", HARNESS), ("sender.py", SENDER)):
        (tmp_path / name).write_text(text, encoding="utf-8")
    log = tmp_path / "log.txt"
    harness = [
        shell,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(tmp_path / "harness.ps1"),
    ]
    harness += ["-Python", sys.executable, "-Worker", str(tmp_path / "worker.py")]
    harness += ["-Module", str(MODULE), "-Log", str(log)]
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW  # wShowWindow 0: hidden
    subprocess.run(
        [sys.executable, str(tmp_path / "sender.py"), str(log), events, *harness],
        creationflags=subprocess.CREATE_NEW_CONSOLE,
        startupinfo=info,
        timeout=60,
        check=True,
    )
    return log.read_text(encoding="utf-8").splitlines()


def woke_on_signal(slept_from: float, sent: float, stopped_at: float) -> bool | None:
    """Did the idle wait end on the Ctrl+C (True) or on its 20 s timeout, the old bug (False)?

    Measured from when Ctrl+C was actually sent, so a slow runner's startup does not count. Waking on the signal
    takes about 1 s (Stopper.sleep polls); the old single wait woke on its 20 s timeout. None when a loaded runner
    sent the Ctrl+C so late (over 12 s into the wait) that a timeout wake also lands within 8 s of it: then the two
    cannot be told apart, which failed CI once with the fix in place (ready 659.5, stopped 679.5, 2026-12-19).
    """
    if sent - slept_from > 12:
        return None
    return stopped_at - sent < 8 and stopped_at - slept_from < 19.5


@pytest.mark.parametrize(
    ("slept_from", "sent", "stopped_at", "verdict"),
    [
        (100.0, 101.2, 102.1, True),  # woke on the signal
        (100.0, 101.2, 120.0, False),  # the old bug: slept out its 20 s
        (100.0, 108.0, 120.0, False),  # late sender, still distinguishable: 12 s after the signal
        (
            659.546,
            672.5,
            679.546,
            None,
        ),  # the CI run: sent 13 s in, so a timeout wake looks like a fast one
    ],
)
def test_the_wake_verdict_tells_a_late_sender_from_the_old_bug(
    slept_from, sent, stopped_at, verdict
):
    assert woke_on_signal(slept_from, sent, stopped_at) is verdict


def _times(log: list[str]) -> tuple[float, float, float]:
    def at(prefix: str) -> float:
        return float(next(l for l in log if l.startswith(prefix)).rsplit(" ", 1)[1])

    return at("shown: ready at "), at("send C at "), at("shown: stopping at ")


@pytest.mark.parametrize("shell", SHELLS, ids=lambda s: Path(s).stem)
def test_one_ctrl_c_is_seen_at_once_and_the_window_keeps_showing_the_worker(tmp_path, shell):
    log = run_case(tmp_path / "1", shell, "C")
    if (
        woke_on_signal(*_times(log)) is None
    ):  # a loaded runner sent late: try once more before giving up
        log = run_case(tmp_path / "2", shell, "C")
    verdict = woke_on_signal(*_times(log))
    if verdict is None:
        slept_from, sent, _ = _times(log)
        pytest.skip(f"inconclusive twice: Ctrl+C sent {sent - slept_from:.1f} s into the 20 s wait")
    assert verdict, _times(log)
    assert "shown: finished the shot" in log  # PowerShell stayed in its read loop
    assert log[-2:] == ["read loop ended", "exit 0"]


@pytest.mark.parametrize("shell", SHELLS, ids=lambda s: Path(s).stem)
def test_a_second_ctrl_c_exits_now_in_view(tmp_path, shell):
    log = run_case(tmp_path, shell, "C,C")
    assert any(l.startswith("shown: stopping at ") for l in log)
    assert "shown: finished the shot" not in log
    assert log[-2:] == ["read loop ended", "exit 130"]


@pytest.mark.parametrize("shell", SHELLS, ids=lambda s: Path(s).stem)
def test_ctrl_break_exits_the_worker_and_not_into_the_debugger(tmp_path, shell):
    log = run_case(tmp_path, shell, "B")
    assert "harness hung" not in log
    assert log[-2:] == ["read loop ended", "exit 130"]
