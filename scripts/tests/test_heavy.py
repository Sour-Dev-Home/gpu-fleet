"""scripts/heavy.py (ADR 0122): the memory gate. Free memory is faked with FLEET_GATE_TEST_FREE_MB, the ledger folder
with FLEET_GATE_DIR, so every test runs on any OS."""

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import gitbash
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
        FLEET_GATE_TEST="1",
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
        assert set(e) == {"pid", "step", "cost_mb", "admitted_at", "started"}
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
        ["bash", "scripts/check.sh"],  # bare-ok: data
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
        assert (
            {"measured_mb", "cost_mb", "source", "patterns"}
            <= set(s)
            <= {
                "measured_mb",
                "cost_mb",
                "source",
                "patterns",
                "repo_marker",
                "note",
            }
        ), name
        assert isinstance(s["measured_mb"], int) and s["measured_mb"] > 0, name
        expected = (
            -(-(s["measured_mb"] * 12) // 1000) * 100
        )  # ceil(measured * 1.2 / 100) * 100, in integers
        assert s["cost_mb"] == expected, name
        assert "csv" in s["source"] and s["patterns"], name


def test_mod_check_full_row():
    s = COSTS["mod-check-full"]
    assert (s["measured_mb"], s["cost_mb"]) == (4130, 5000)
    assert "laptop" in s["source"] and "laptop-mod-check-full-20261219-234918.csv" in s["source"]
    assert (
        s["repo_marker"] == "Metaphor.slnx"
        and COSTS["check-full"]["repo_marker"] == "observability/step-costs.json"
    )


def test_mod_check_full_is_admitted_and_run(tmp_path):
    r = run_gate(tmp_path, 20000, "mod-check-full", *OK)
    assert (r.returncode, "ran" in r.stdout) == (0, True)
    assert ledger(tmp_path) == []


def test_step_costs_patterns_compile():
    import re

    for s in COSTS.values():
        for p in s["patterns"]:
            re.compile(p)


def test_machines_map_has_the_laptops_measured_mod_check_full():
    doc = json.loads((ROOT / "observability" / "step-costs.json").read_text(encoding="utf-8"))
    laptop = doc["machines"]["laptop"]
    # ADR 0130: the laptop's own number. 2026-12-20 two-job run: two checks took free memory from ~19.7 GB to a
    # 13.0 GB low, ~3.3 GB per check with its agent; x1.2 rounded up to 100 = 4000 (was 5000, the uncapped build)
    assert laptop == {"mod-check-full": 4000}
    assert doc["steps"]["mod-check-full"]["cost_mb"] == 5000  # the top level stays as it was


DOC = {
    "steps": {"a": {"cost_mb": 3000}, "b": {"cost_mb": 1000}},
    "machines": {"laptop": {"a": 5000}, "pc": {"a": 4000, "c": 700}},
}


def test_cost_lookup_prefers_the_machines_own_number():
    h = load_module()
    assert h.step_cost(DOC, "a", "laptop") == 5000
    assert h.step_cost(DOC, "a", "pc") == 4000


def test_cost_lookup_is_case_insensitive_on_the_machine_name():
    assert load_module().step_cost(DOC, "a", "LAPTOP") == 5000


def test_cost_lookup_falls_back_to_the_highest_known_number():
    h = load_module()
    assert h.step_cost(DOC, "a", "other") == 5000  # the top-level 3000, laptop 5000, pc 4000
    assert h.step_cost(DOC, "c", "laptop") == 700  # only another machine knows it
    assert h.step_cost(DOC, "b", "laptop") == 1000  # only the top level knows it
    assert h.step_cost(DOC, "zzz", "laptop") is None


def test_cost_lookup_without_a_machines_map():
    assert load_module().step_cost({"steps": {"a": {"cost_mb": 3000}}}, "a", "x") == 3000


def test_gate_names_the_machine_from_fleet_machine(monkeypatch):
    h = load_module()
    monkeypatch.setenv("FLEET_MACHINE", "Laptop")
    assert h.machine_name() == "laptop"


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

    shell = shutil.which("pwsh")  # heavy.ps1 refuses Windows PowerShell 5.1
    if not shell:
        pytest.skip("pwsh 7 is not installed")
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
    bash = gitbash.BASH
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


# ---- review round: .sh steps, lock deadline, pid reuse, test latch, small fixes ----


def test_with_shell_prepends_bash_for_sh_on_windows_only():
    h = load_module()
    bash = "C:/Program Files/Git/bin/bash.exe"
    assert h.with_shell(["scripts/check.sh", "full"], "win32", lambda: bash) == [
        bash,
        "scripts/check.sh",
        "full",
    ]
    assert h.with_shell(["scripts/check.sh"], "linux", lambda: bash) == ["scripts/check.sh"]
    assert h.with_shell(["python", "x.py"], "win32", lambda: bash) == ["python", "x.py"]
    with pytest.raises(h.NoBash):
        h.with_shell(["scripts/check.sh"], "win32", lambda: None)


@pytest.mark.parametrize("word", ["bash", "BASH.EXE", "sh", "Sh.exe"])  # bare-ok: data
def test_with_shell_maps_a_bare_bash_to_git_bash_on_windows(word):
    # CreateProcess resolves a bare `bash` to System32's WSL launcher, which silently tests nothing.
    h = load_module()
    bash = "C:/Program Files/Git/bin/bash.exe"
    assert h.with_shell([word, "scripts/check.sh"], "win32", lambda: bash) == [
        bash,
        "scripts/check.sh",
    ]


def test_with_shell_leaves_an_explicit_bash_path_alone():
    h = load_module()
    for word in (
        "C:/Program Files/Git/bin/bash.exe",
        "/usr/bin/bash",
        "./bash",
        "bashful",
        "bash2",
    ):
        cmd = [word, "-c", "true"]
        assert h.with_shell(cmd, "win32", lambda: "X") == cmd


def test_with_shell_bare_bash_unchanged_off_windows():
    h = load_module()
    cmd = ["bash", "-c", "true"]  # bare-ok: data
    assert h.with_shell(cmd, "linux", lambda: "X") == cmd


def test_with_shell_bare_bash_without_git_bash_raises():
    h = load_module()
    with pytest.raises(h.NoBash):
        h.with_shell(["bash", "scripts/check.sh"], "win32", lambda: None)  # bare-ok: data


def test_find_bash_skips_wsl_and_store_stubs(tmp_path):
    h = load_module()
    sys32 = tmp_path / "Windows" / "System32"
    apps = tmp_path / "WindowsApps"
    git = tmp_path / "Git" / "bin"
    for d in (sys32, apps, git):
        d.mkdir(parents=True)
        (d / "bash.exe").write_text("", encoding="utf-8")
    path = os.pathsep.join([str(sys32), str(apps), str(git)])
    assert h.find_bash(path, "win32") == str(git / "bash.exe")
    assert h.find_bash(os.pathsep.join([str(sys32), str(apps)]), "win32") is None


@pytest.mark.skipif(sys.platform != "win32", reason="a .sh cannot be started directly on Windows")
def test_sh_step_runs_on_windows_and_passes_exit_code(tmp_path):
    script = tmp_path / "step.sh"
    script.write_text("echo from-sh\nexit 5\n", encoding="utf-8", newline="\n")
    r = run_gate(tmp_path, 20000, "check-full", script.as_posix())
    assert (r.returncode, "from-sh" in r.stdout) == (5, True)
    assert "Traceback" not in r.stderr


def test_unstartable_command_prints_a_message_not_a_traceback(tmp_path):
    bad = tmp_path / "notexec.bin"
    bad.write_text("not a program", encoding="utf-8")
    r = run_gate(tmp_path, 20000, "check-full", str(bad))
    assert r.returncode != 0 and "Traceback" not in r.stderr and "heavy:" in r.stderr
    assert ledger(tmp_path) == []


def test_lock_wait_has_a_deadline(tmp_path):
    h = load_module()
    d = tmp_path / "gate"
    with (
        h.ledger_lock(d),
        pytest.raises(h.LockTimeout),
        h.ledger_lock(d, deadline=time.monotonic() + 0.3),
    ):
        pass


def test_gate_honours_max_wait_while_the_lock_is_held(tmp_path):
    h = load_module()
    with h.ledger_lock(tmp_path / "gate"):
        r = run_gate(tmp_path, 20000, "check-full", *OK, wait_min=0.03)
    assert r.returncode == 75
    assert "lock" in r.stderr and "ran" not in r.stdout


def test_shutdown_timeout_is_30_seconds(monkeypatch):
    h = load_module()
    seen = {}
    monkeypatch.setattr(h.subprocess, "run", lambda *a, **k: seen.update(k))
    h.shutdown_build_server([])
    assert seen["timeout"] == 30


def test_entry_records_process_creation_time(tmp_path):
    h = load_module()
    me = h.proc_start(os.getpid())
    assert isinstance(me, int) and me > 0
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
        assert e["started"] == h.proc_start(e["pid"])
    finally:
        p.wait(timeout=30)


def test_reused_pid_with_wrong_creation_time_is_dropped(tmp_path):
    h = load_module()
    d = tmp_path / "gate"
    good = {**entry(), "started": h.proc_start(os.getpid())}
    stale = {**entry(), "started": h.proc_start(os.getpid()) + 10_000_000}
    seed(tmp_path, [good, stale])
    assert h.read_ledger(d) == [good]


def test_test_hooks_need_the_latch(monkeypatch, capsys):
    h = load_module()
    monkeypatch.setenv("FLEET_GATE_TEST_FREE_MB", "12345")
    monkeypatch.delenv("FLEET_GATE_TEST", raising=False)
    assert h.free_mb() != 12345
    assert capsys.readouterr().err == ""
    monkeypatch.setenv("FLEET_GATE_TEST", "1")
    assert h.free_mb() == 12345
    assert capsys.readouterr().err.count("test hook") == 1
    h.free_mb()
    assert capsys.readouterr().err == ""  # one warning, not one per read


def test_refused_poll_does_not_rewrite_the_ledger(tmp_path, monkeypatch):
    h = load_module()
    monkeypatch.setenv("FLEET_GATE_TEST", "1")
    monkeypatch.setenv("FLEET_GATE_TEST_FREE_MB", "100")
    d = tmp_path / "gate"
    seed(tmp_path, [entry(age_s=400)])
    writes = []
    monkeypatch.setattr(h, "write_ledger", lambda *a: writes.append(a))
    assert h.try_admit(d, "check-full", CHECK, None)[0] is False
    assert writes == []


def test_refused_poll_persists_dropped_entries(tmp_path, monkeypatch):
    h = load_module()
    monkeypatch.setenv("FLEET_GATE_TEST", "1")
    monkeypatch.setenv("FLEET_GATE_TEST_FREE_MB", "100")
    seed(tmp_path, [{**entry(), "started": 1}])
    assert h.try_admit(tmp_path / "gate", "check-full", CHECK, None)[0] is False
    assert ledger(tmp_path) == []


def test_release_failure_does_not_mask_the_exit_code(tmp_path):
    code = (
        "import importlib.util,sys\n"
        f"s=importlib.util.spec_from_file_location('h', r'{HEAVY}'); h=importlib.util.module_from_spec(s); s.loader.exec_module(h)\n"
        "h.write_ledger_orig=h.write_ledger\n"
        "calls=[]\n"
        "def w(d, e):\n"
        "    calls.append(1)\n"
        "    if len(calls) > 1: raise OSError('disk gone')\n"
        "    return h.write_ledger_orig(d, e)\n"
        "h.write_ledger=w\n"
        "sys.exit(h.main(['check-full','--',sys.executable,'-c','import sys; sys.exit(7)']))\n"
    )
    r = subprocess.run(
        [PY, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        env=gate_env(tmp_path, 20000),
        check=False,
    )
    assert r.returncode == 7 and "Traceback" not in r.stderr and "release" in r.stderr


@pytest.mark.parametrize("flag", ["-nr:true", "/nr:false", "-nodeReuse:true", "/nodereuse:true"])
def test_existing_node_reuse_flag_is_respected(flag):
    h = load_module()
    out = h.dotnet_args(["dotnet", "build", flag, "x.slnx"])
    assert out == ["dotnet", "build", "-m:4", flag, "x.slnx"]


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell 5.1 exists on Windows only")
def test_powershell_5_is_refused(tmp_path):
    import shutil

    ps5 = shutil.which("powershell")
    if not ps5:
        pytest.skip("Windows PowerShell is not installed")
    r = subprocess.run(
        [
            ps5,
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
    assert r.returncode == 2 and "pwsh 7" in (r.stderr + r.stdout)


def test_bash_wrapper_skips_the_store_python_stub(tmp_path):
    import shutil

    bash = gitbash.BASH
    if not bash:
        pytest.skip("bash is not installed")
    stub = tmp_path / "WindowsApps"
    real = tmp_path / "real"
    stub.mkdir()
    real.mkdir()
    for name in ("python", "python3"):
        (stub / name).write_text(
            "#!/bin/sh\necho STORE-STUB >&2\nexit 9\n", encoding="utf-8", newline="\n"
        )
    (real / "python").write_text(
        f'#!/bin/sh\nexec "{Path(PY).as_posix()}" "$@"\n', encoding="utf-8", newline="\n"
    )
    for f in (*stub.iterdir(), *real.iterdir()):
        f.chmod(0o755)
    bin_dir = Path(bash).parent
    dirs = [stub, real, bin_dir, bin_dir.parent / "usr" / "bin"]
    env = gate_env(tmp_path, 20000)
    env["PATH"] = os.pathsep.join(str(d) for d in dirs)
    if shutil.which("uv", path=env["PATH"]):
        pytest.skip("uv is on the minimal PATH; the wrapper would take the uv branch")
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
        env=env,
        check=False,
    )
    assert "STORE-STUB" not in r.stderr and r.returncode == 3, r.stderr
