"""scripts/heavy.py (ADR 0122): the memory gate. Free memory is faked with FLEET_GATE_TEST_FREE_MB, the ledger folder
with FLEET_GATE_DIR, so every test runs on any OS."""

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HEAVY = ROOT / "scripts" / "heavy.py"
COSTS = json.loads((ROOT / "observability" / "step-costs.json").read_text(encoding="utf-8"))[
    "steps"
]
PY = sys.executable


def load_module():
    spec = importlib.util.spec_from_file_location("heavy_under_test", HEAVY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def gate_env(tmp_path, free_mb, **extra):
    env = dict(os.environ)
    env.update(
        FLEET_GATE_DIR=str(tmp_path / "gate"),
        FLEET_GATE_TEST_FREE_MB=str(free_mb),
        FLEET_GATE_TEST_POLL_S="0.2",
    )
    env.pop("FLEET_GATE_RESERVE_GB", None)
    env.update({k: str(v) for k, v in extra.items()})
    return env


def gate_cmd(step, *child, wait_min=None):
    cmd = [PY, str(HEAVY), step]
    if wait_min is not None:
        cmd += ["--max-wait-min", str(wait_min)]
    return cmd + ["--", *child]


def run_gate(tmp_path, free_mb, step, *child, wait_min=None, **extra):
    return subprocess.run(
        gate_cmd(step, *child, wait_min=wait_min),
        capture_output=True,
        text=True,
        timeout=60,
        env=gate_env(tmp_path, free_mb, **extra),
        check=False,
    )


def seed(tmp_path, entries):
    d = tmp_path / "gate"
    d.mkdir(parents=True, exist_ok=True)
    (d / "admitted.json").write_text(json.dumps(entries), encoding="utf-8")


def ledger(tmp_path):
    p = tmp_path / "gate" / "admitted.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def entry(step="check-full", pid=None, age_s=10, cost=None):
    return {
        "pid": os.getpid() if pid is None else pid,
        "step": step,
        "cost_mb": COSTS[step]["cost_mb"] if cost is None else cost,
        "admitted_at": time.time() - age_s,
    }


OK = [PY, "-c", "print('ran')"]
CHECK = COSTS["check-full"]["cost_mb"]
RESERVE = 4096


def test_admits_and_passes_exit_code_through(tmp_path):
    r = run_gate(tmp_path, 20000, "check-full", PY, "-c", "import sys; print('out'); sys.exit(7)")
    assert (r.returncode, "out" in r.stdout) == (7, True)
    assert ledger(tmp_path) == []


def test_unknown_step_is_refused(tmp_path):
    r = run_gate(tmp_path, 20000, "ghidra", *OK)
    assert r.returncode == 2
    assert "unknown step" in r.stderr and "ran" not in r.stdout


def test_missing_command_is_refused(tmp_path):
    r = subprocess.run(
        [PY, str(HEAVY), "check-full"],
        capture_output=True,
        text=True,
        env=gate_env(tmp_path, 20000),
        timeout=30,
        check=False,
    )
    assert r.returncode == 2


def test_command_that_cannot_start_clears_entry(tmp_path):
    r = run_gate(tmp_path, 20000, "check-full", "definitely-not-a-program-xyz")
    assert r.returncode != 0
    assert ledger(tmp_path) == []


def test_waits_below_reserve_then_exits_75_with_agent_command(tmp_path):
    r = run_gate(tmp_path, RESERVE + CHECK - 1, "check-full", *OK, wait_min=0.03)
    assert r.returncode == 75
    assert "waiting" in r.stderr and "reserve" in r.stderr
    assert "fleet-agent submit" in r.stderr and "--profile" in r.stderr and "--base" in r.stderr
    assert "ran" not in r.stdout


def test_admits_at_exact_boundary(tmp_path):
    assert run_gate(tmp_path, RESERVE + CHECK, "check-full", *OK).returncode == 0


def test_reserve_override_in_gb(tmp_path):
    free = 2000 + CHECK
    assert run_gate(tmp_path, free, "check-full", *OK, wait_min=0.03).returncode == 75
    r = run_gate(tmp_path, free, "check-full", *OK, FLEET_GATE_RESERVE_GB="1")
    assert r.returncode == 0


def test_warming_step_cost_is_subtracted(tmp_path):
    # Room for one check on its own, but a check admitted 10 s ago has not shown in free memory yet.
    seed(tmp_path, [entry(age_s=10)])
    r = run_gate(tmp_path, RESERVE + CHECK + 500, "check-full", *OK, wait_min=0.03)
    assert r.returncode == 75


def test_step_past_warm_up_is_not_subtracted(tmp_path):
    seed(tmp_path, [entry(age_s=200)])
    assert run_gate(tmp_path, RESERVE + CHECK + 500, "check-full", *OK).returncode == 0


def test_dead_process_entry_is_dropped(tmp_path):
    dead = subprocess.Popen([PY, "-c", "pass"])
    dead.wait()
    seed(tmp_path, [entry(pid=dead.pid, age_s=10)])
    assert run_gate(tmp_path, RESERVE + CHECK + 500, "check-full", *OK).returncode == 0
    assert ledger(tmp_path) == []


def test_ledger_entry_has_fields_while_running(tmp_path):
    p = subprocess.Popen(
        gate_cmd("check-full", PY, "-c", "import time; time.sleep(3)"),
        env=gate_env(tmp_path, 20000),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.time() + 20
        while time.time() < deadline and not ledger(tmp_path):
            time.sleep(0.1)
        (e,) = ledger(tmp_path)
        assert set(e) == {"pid", "step", "cost_mb", "admitted_at"}
        assert (e["step"], e["cost_mb"]) == ("check-full", CHECK)
    finally:
        p.wait(timeout=30)
    assert ledger(tmp_path) == []


def test_two_gates_at_once_with_room_for_one(tmp_path):
    # FLEET_GATE_TEST_HOLD_MS widens the read-decide-write window; only the lock keeps both from being admitted.
    env = gate_env(tmp_path, RESERVE + CHECK + 500, FLEET_GATE_TEST_HOLD_MS=700)
    cmd = gate_cmd("check-full", PY, "-c", "import time; time.sleep(4)", wait_min=0.05)
    procs = [
        subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for _ in range(2)
    ]
    codes = sorted(p.wait(timeout=60) for p in procs)
    for p in procs:
        p.stdout.close()
        p.stderr.close()
    assert codes == [0, 75]


def test_two_gates_both_admitted_when_room_for_both(tmp_path):
    env = gate_env(tmp_path, RESERVE + 2 * CHECK + 500, FLEET_GATE_TEST_HOLD_MS=300)
    cmd = gate_cmd("check-full", *OK)
    procs = [
        subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for _ in range(2)
    ]
    codes = [p.wait(timeout=60) for p in procs]
    for p in procs:
        p.stdout.close()
        p.stderr.close()
    assert codes == [0, 0]


# ---- C# builds ----


def test_dotnet_gets_node_cap_and_no_reuse():
    h = load_module()
    assert h.dotnet_args(["dotnet", "build", "x.slnx"]) == [
        "dotnet",
        "build",
        "-m:4",
        "-nodeReuse:false",
        "x.slnx",
    ]
    assert h.dotnet_args(["dotnet", "test"])[2:4] == ["-m:4", "-nodeReuse:false"]
    assert h.dotnet_args(["dotnet.exe", "restore"])[2] == "-m:4"


@pytest.mark.parametrize("flag", ["-m", "-m:2", "/m", "/m:8", "--maxcpucount", "-maxcpucount:3"])
def test_dotnet_with_its_own_m_is_left_alone(flag):
    h = load_module()
    cmd = ["dotnet", "build", flag, "x.slnx"]
    assert h.dotnet_args(cmd) == cmd


def test_other_commands_are_left_alone():
    h = load_module()
    for cmd in (
        ["dotnet", "--version"],
        ["dotnet", "build-server", "shutdown"],
        ["bash", "scripts/check.sh"],
    ):
        assert h.dotnet_args(cmd) == cmd


def test_dotnet_args_go_before_a_double_dash():
    h = load_module()
    out = h.dotnet_args(["dotnet", "test", "--", "RunConfiguration.X=1"])
    assert out[:4] == ["dotnet", "test", "-m:4", "-nodeReuse:false"] and out[4:] == [
        "--",
        "RunConfiguration.X=1",
    ]


def test_build_server_shutdown_runs_when_last_dotnet_step(tmp_path):
    log = tmp_path / "shutdown.log"
    r = run_gate(tmp_path, 20000, "dotnet", *OK, FLEET_GATE_TEST_SHUTDOWN_LOG=log)
    assert r.returncode == 0
    assert log.exists() and "build-server shutdown" in log.read_text(encoding="utf-8")


def test_build_server_shutdown_skipped_while_another_dotnet_step_runs(tmp_path):
    log = tmp_path / "shutdown.log"
    seed(tmp_path, [entry(step="dotnet", age_s=400)])
    r = run_gate(tmp_path, 20000, "dotnet", *OK, FLEET_GATE_TEST_SHUTDOWN_LOG=log)
    assert r.returncode == 0
    assert not log.exists()
    assert [e["step"] for e in ledger(tmp_path)] == ["dotnet"]  # the other step's entry stays


def test_build_server_shutdown_not_run_after_a_check_step(tmp_path):
    log = tmp_path / "shutdown.log"
    run_gate(tmp_path, 20000, "check-full", *OK, FLEET_GATE_TEST_SHUTDOWN_LOG=log)
    assert not log.exists()


def test_a_dead_dotnet_entry_does_not_block_shutdown(tmp_path):
    dead = subprocess.Popen([PY, "-c", "pass"])
    dead.wait()
    log = tmp_path / "shutdown.log"
    seed(tmp_path, [entry(step="dotnet", pid=dead.pid, age_s=400)])
    run_gate(tmp_path, 20000, "dotnet", *OK, FLEET_GATE_TEST_SHUTDOWN_LOG=log)
    assert log.exists()


# ---- step-costs.json ----


def test_step_costs_schema_and_rule():
    assert COSTS, "no steps"
    for name, s in COSTS.items():
        assert set(s) == {"measured_mb", "cost_mb", "source", "patterns"}, name
        assert isinstance(s["measured_mb"], int) and s["measured_mb"] > 0, name
        expected = (
            -(-(s["measured_mb"] * 12) // 1000) * 100
        )  # ceil(measured * 1.2 / 100) * 100, in integers
        assert s["cost_mb"] == expected, name
        assert "csv" in s["source"] and s["patterns"], name


def test_step_costs_patterns_compile():
    import re

    for s in COSTS.values():
        for p in s["patterns"]:
            re.compile(p)


def test_step_costs_measured_values():
    assert (COSTS["check-full"]["measured_mb"], COSTS["dotnet"]["measured_mb"]) == (2495, 2992)


def test_parse_accepts_a_missing_double_dash_because_powershell_eats_it():
    h = load_module()
    assert h.parse(["dotnet", "--", "dotnet", "test", "--", "x"]) == (
        "dotnet",
        20.0,
        ["dotnet", "test", "--", "x"],
    )
    assert h.parse(["dotnet", "dotnet", "test", "--", "x"]) == (
        "dotnet",
        20.0,
        ["dotnet", "test", "--", "x"],
    )
    assert h.parse(["dotnet", "--max-wait-min", "2.5", "--", "a"]) == ("dotnet", 2.5, ["a"])
    assert h.parse(["dotnet"]) is None and h.parse(["dotnet", "--"]) is None and h.parse([]) is None


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell entry point is tested on Windows")
def test_powershell_entry_point_passes_exit_code_through(tmp_path):
    import shutil

    shell = shutil.which("pwsh") or shutil.which("powershell")
    if not shell:
        pytest.skip("PowerShell is not installed")
    r = subprocess.run(
        [
            shell,
            "-NoProfile",
            "-Command",
            f"& '{ROOT / 'scripts' / 'heavy.ps1'}' check-full -- '{PY}' -c 'import sys; sys.exit(4)'; exit $LASTEXITCODE",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        env=gate_env(tmp_path, 20000),
        check=False,
    )
    assert r.returncode == 4


def test_bash_entry_point_passes_exit_code_through(tmp_path):
    import shutil

    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash is not installed")
    r = subprocess.run(
        [
            bash,
            str(ROOT / "scripts" / "heavy"),
            "check-full",
            "--",
            PY,
            "-c",
            "import sys; sys.exit(3)",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        env=gate_env(tmp_path, 20000),
        check=False,
    )
    assert r.returncode == 3
