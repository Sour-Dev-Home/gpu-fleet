"""ansible/ (ADR 0036, Q136-Q139): the homelab workers' configuration, checked as text plus the inventory script.

ansible-lint and `ansible-playbook --syntax-check` run in CI; these guard the decisions a lint cannot know: the
token stays out of output, the firewall's scope, the service's restart policy and hardening, and pinned installs.
"""

import importlib.util
import json
import re
import shlex
import subprocess
from pathlib import Path

import gitbash
import pytest

ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = ROOT / "ansible"
ROLES = ANSIBLE / "roles"


def read(rel: str) -> str:
    return (ANSIBLE / rel).read_text(encoding="utf-8")


def task(tasks: str, name_start: str) -> str:
    """One task's text: from its `- name:` line to the next one."""
    blocks = re.split(r"\n(?=- name: )", tasks)
    found = [b for b in blocks if b.lstrip().startswith(f"- name: {name_start}")]
    assert len(found) == 1, name_start
    return found[0]


# --- the inventory script ---

spec = importlib.util.spec_from_file_location(
    "homelab_inventory", ANSIBLE / "inventory" / "homelab.py"
)
inv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inv)

GOOD = {"fleet-hl-1": "10.0.0.5", "fleet-hl-2": "10.0.0.6"}


def test_the_inventory_is_one_group_with_each_address():
    out = inv.inventory(json.dumps(GOOD))
    assert out["homelab"]["hosts"] == ["fleet-hl-1", "fleet-hl-2"]
    assert out["_meta"]["hostvars"]["fleet-hl-2"] == {"ansible_host": "10.0.0.6"}


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "not json",
        "[]",
        "{}",
        json.dumps({"fleet-hl-1": "10.0.0.5; rm -rf /"}),
        json.dumps({"fleet-hl-1": "8.8.8.8"}),  # public: never a homelab VM
        json.dumps({"fleet-hl-1": "127.0.0.1"}),  # is_private, but not a LAN address
        json.dumps({"fleet-hl-1": "0.0.0.0"}),
        json.dumps({"fleet-hl-1": "169.254.1.1"}),
        json.dumps({"fleet-hl-1": "255.255.255.255"}),
        json.dumps({"fleet-hl-1": 5}),
        json.dumps({"web-1": "10.0.0.5"}),
        json.dumps({"fleet-hl-1 ansible_host=x": "10.0.0.5"}),
    ],
)
def test_the_inventory_refuses_anything_else(raw):
    with pytest.raises(SystemExit):
        inv.inventory(raw)


def test_the_inventory_answers_list_and_host(capsys):
    env = {"FLEET_HOMELAB_WORKERS": json.dumps(GOOD)}
    assert inv.main(["homelab.py", "--list"], env) == 0
    assert json.loads(capsys.readouterr().out)["homelab"]["hosts"] == ["fleet-hl-1", "fleet-hl-2"]
    inv.main(["homelab.py", "--host", "fleet-hl-1"], env)
    assert json.loads(capsys.readouterr().out) == {"ansible_host": "10.0.0.5"}


# --- the play ---


def test_base_and_firewall_run_before_the_worker():
    site = read("site.yml")
    assert re.findall(r"^\s+- (\w+)$", site, re.MULTILINE) == ["base", "firewall", "fleet_worker"]
    assert "hosts: homelab" in site


def test_no_address_is_committed():
    for path in ANSIBLE.rglob("*"):
        if path.is_file() and path.suffix in {".yml", ".j2", ".cfg", ".sh", ".py", ".md"}:
            text = path.read_text(encoding="utf-8")
            if path.name == "homelab.py":
                continue  # no literal there either, but its docstring names the variable, not an address
            assert not re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", text), path


# --- the firewall (Q130) ---

NFT = (ROLES / "firewall" / "templates" / "nftables.conf.j2").read_text(encoding="utf-8")
FIREWALL = (ROLES / "firewall" / "tasks" / "main.yml").read_text(encoding="utf-8")


def test_one_inet_table_drops_inbound_by_default():
    assert "table inet filter" in NFT
    input_chain = re.search(r"chain input \{(.*?)\n  \}", NFT, re.DOTALL).group(1)
    assert "policy drop;" in input_chain
    assert "ct state established,related accept" in input_chain
    assert re.search(r"chain forward \{[^}]*policy drop;", NFT)


def test_ssh_only_from_the_lan_and_only_over_ipv4():
    ssh_rules = [line.strip() for line in NFT.splitlines() if "dport 22" in line]
    assert ssh_rules == ["ip saddr {{ firewall_lan_cidr }} tcp dport 22 accept"]
    assert "ip6 saddr" not in NFT


def test_the_lan_comes_from_facts_and_is_bounded():
    assert "ansible_facts['default_ipv4']['network']" in FIREWALL
    assert "| int) >= 16" in FIREWALL


def test_the_rules_refuse_to_lock_out_the_control_node():
    guard = task(FIREWALL, "Refuse to apply rules that would lock out")
    assert 'os.environ["SSH_CONNECTION"]' in guard
    assert "not in ipaddress.ip_network(" in guard
    assert "become: false" in guard  # sudo drops SSH_CONNECTION
    assert FIREWALL.index("lock out this control node") < FIREWALL.index(
        "- name: Write the firewall rules"
    )


def test_rules_are_checked_before_they_replace_the_file():
    write = task(FIREWALL, "Write the firewall rules")
    assert "validate: nft -c -f %s" in write
    assert "notify: Reload nftables" in write


# --- the worker (Q136, Q137, Q139) ---

WORKER = (ROLES / "fleet_worker" / "tasks" / "main.yml").read_text(encoding="utf-8")
DEFAULTS = (ROLES / "fleet_worker" / "defaults" / "main.yml").read_text(encoding="utf-8")
UNIT = (ROLES / "fleet_worker" / "templates" / "fleet-worker.service.j2").read_text(
    encoding="utf-8"
)
ENV = (ROLES / "fleet_worker" / "templates" / "env.j2").read_text(encoding="utf-8")
REQS = (ROLES / "fleet_worker" / "files" / "requirements.txt").read_text(encoding="utf-8")


def test_the_token_never_reaches_output():
    env_task = task(WORKER, "Write the worker's environment")
    assert "no_log: true" in env_task
    assert "diff: false" in env_task
    assert 'mode: "0600"' in env_task
    assert "owner: root" in env_task
    assert "no_log: true" in task(WORKER, "Check the run brought")


def test_the_token_is_checked_against_the_url_safe_alphabet():
    # A newline or $ would be reinterpreted by systemd's EnvironmentFile parser.
    assert "fleet_worker_token is match('^[A-Za-z0-9_-]{32,128}$')" in task(
        WORKER, "Check the run brought"
    )


def test_a_restart_first_clears_a_hit_start_limit():
    handlers = (ROLES / "fleet_worker" / "handlers" / "main.yml").read_text(encoding="utf-8")
    assert handlers.count("listen: Restart the worker") == 2
    assert handlers.index("systemctl reset-failed fleet-worker") < handlers.index(
        "state: restarted"
    )


def test_every_service_action_tolerates_check_mode_only():
    # A fresh VM in --check has no nftables or fleet-worker unit yet (nothing was really installed). Errors are
    # ignored in check mode only: a real run still fails on a missing or broken unit.
    files = [
        ROLES / "firewall" / "tasks" / "main.yml",
        ROLES / "firewall" / "handlers" / "main.yml",
        ROLES / "fleet_worker" / "tasks" / "main.yml",
        ROLES / "fleet_worker" / "handlers" / "main.yml",
    ]
    blocks = []
    for f in files:
        text = f.read_text(encoding="utf-8")
        blocks += [
            b for b in re.split(r"\n(?=- name: )", text) if "ansible.builtin.systemd_service:" in b
        ]
    assert len(blocks) == 4
    for b in blocks:
        reg = re.search(r"register: (\w+)", b).group(1)
        assert f"- {reg} is failed" in b, b.splitlines()[0]
        # Only the missing-unit error, only in check mode: a typo'd or deleted unit still fails --check.
        assert (
            f"not (ansible_check_mode and 'Could not find the requested service' in ({reg}.msg" in b
        )
    every = "\n".join(f.read_text(encoding="utf-8") for f in ROLES.glob("*/*/main.yml"))
    assert "ignore_errors" not in every


def test_handlers_run_even_when_a_later_task_fails():
    assert "force_handlers = True" in read("ansible.cfg")


def test_package_lists_are_refreshed_first_even_in_check_mode():
    # The cloud image has empty lists: without a refresh, --check (and a run that trusts a fresh-looking
    # but empty cache) fails with "No package matching 'nftables' is available".
    base = (ROLES / "base" / "tasks" / "main.yml").read_text(encoding="utf-8")
    refresh = task(base, "Refresh the package lists")
    assert "update_cache: true" in refresh
    assert "check_mode: false" in refresh
    assert "changed_when: false" in refresh
    assert "timeout: 300" in refresh  # no DNS or internet fails in minutes, not a silent hang
    dns = task(base, "Check the VM can resolve")
    assert "getent hosts deb.debian.org" in dns and "check_mode: false" in dns
    assert base.index("Check the VM can resolve") < base.index("Refresh the package lists")
    assert "cache_valid_time" not in re.sub(
        r"#.*", "", base
    )  # comments may explain it; no task may use it
    assert base.index("Refresh the package lists") < base.index("Install the packages")


def test_the_target_can_run_the_pip_module():
    assert "python3-packaging" in (ROLES / "base" / "tasks" / "main.yml").read_text(
        encoding="utf-8"
    )


def test_the_token_and_urls_come_from_the_run_not_the_repo():
    for var, env in [
        ("fleet_worker_token", "FLEET_WORKER_TOKEN"),
        ("fleet_worker_broker_url", "FLEET_BROKER_URL"),
        ("fleet_worker_results_host", "FLEET_RESULTS_HOST"),
    ]:
        assert f"{var}: \"{{{{ lookup('ansible.builtin.env', '{env}') }}}}\"" in DEFAULTS


def test_the_worker_identifies_as_its_vm():
    assert "FLEET_WORKER_ID={{ inventory_hostname }}" in ENV
    assert "FLEET_RUNNER={{ fleet_worker_runner }}" in ENV
    assert "fleet_worker_runner: echo" in DEFAULTS


def test_the_wheel_is_pinned_by_version_and_hash():
    assert re.search(r'fleet_worker_wheel_sha256: "[0-9a-f]{64}"', DEFAULTS)
    assert 'fleet_worker_version: "0.0.2"' in DEFAULTS
    assert "releases/download/worker-v{{ fleet_worker_version }}/" in DEFAULTS
    download = task(WORKER, "Download the worker wheel")
    assert 'checksum: "sha256:{{ fleet_worker_wheel_sha256 }}"' in download
    assert "extra_args: --no-deps" in task(WORKER, "Install the worker from the checked wheel")


def test_every_dependency_is_pinned_and_hashed():
    pins = re.findall(r"^([A-Za-z0-9_.-]+)==", REQS, re.MULTILINE)
    assert "httpx" in pins
    for pin in pins:
        block = REQS.split(f"{pin}==", 1)[1].split("\n", 1)[1].split("\n# ", 1)[0]
        assert "--hash=sha256:" in block, pin
    assert "extra_args: --require-hashes --no-deps" in task(WORKER, "Install the dependencies")


def unit_section(name: str) -> str:
    return re.search(rf"\[{name}\]\n(.*?)(?=\n\[|\Z)", UNIT, re.DOTALL).group(1)


def test_the_worker_writes_only_inside_its_state_directory():
    # ProtectSystem=strict makes "/" read-only; the worker's default results dir is relative ("results").
    service = unit_section("Service")
    state = re.search(r"^StateDirectory=(\S+)$", service, re.MULTILINE).group(1)
    assert re.search(rf"^WorkingDirectory=/var/lib/{state}$", service, re.MULTILINE)
    results = re.search(r"^Environment=FLEET_RESULTS_DIR=(\S+)$", service, re.MULTILINE).group(1)
    assert results.startswith(f"/var/lib/{state}/")
    # EnvironmentFile= beats Environment=, so setting it in env.j2 would silently undo this.
    env = (ROLES / "fleet_worker" / "templates" / "env.j2").read_text(encoding="utf-8")
    assert "FLEET_RESULTS_DIR" not in env


def test_restart_on_failure_with_a_start_limit():
    service, unit = unit_section("Service"), unit_section("Unit")
    assert re.search(r"^Restart=on-failure$", service, re.MULTILINE)
    assert re.search(r"^RestartSec=30$", service, re.MULTILINE)
    # StartLimit* belong in [Unit]: in [Service] systemd ignores them and a revoked token retries forever.
    assert re.search(r"^StartLimitIntervalSec=600$", unit, re.MULTILINE)
    assert re.search(r"^StartLimitBurst=5$", unit, re.MULTILINE)


@pytest.mark.parametrize(
    "line",
    [
        "User={{ fleet_worker_user }}",
        "NoNewPrivileges=yes",
        "CapabilityBoundingSet=",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "PrivateTmp=yes",
        "MemoryMax=512M",
        "EnvironmentFile=/etc/fleet-worker/env",
    ],
)
def test_the_service_is_hardened(line):
    assert re.search(rf"^{re.escape(line)}$", unit_section("Service"), re.MULTILINE)


def test_the_worker_user_cannot_log_in_or_change_its_code():
    user = task(WORKER, "Create the worker's system user")
    assert "shell: /usr/sbin/nologin" in user
    assert "system: true" in user
    install_dir = task(WORKER, "Create the install directory")
    assert "owner: root" in install_dir


# --- the run path (Q134, Q138) ---

RUN = read("run.sh")


def test_run_sh_reads_the_config_and_maps_the_token():
    assert "set -euo pipefail" in RUN
    assert 'export ANSIBLE_CONFIG="$PWD/ansible.cfg"' in RUN
    # `wsl.exe -e bash` is not a login shell: without this, ansible-playbook (pipx) is not found.
    assert 'export PATH="$HOME/.local/bin:$PATH"' in RUN
    assert 'export FLEET_WORKER_TOKEN="${FLEET_WORKER_TOKEN_HOMELAB:?' in RUN
    assert "unset FLEET_WORKER_TOKEN_HOMELAB" in RUN
    assert "exec ssh-agent bash -c" in RUN


def test_new_host_keys_are_accepted_changed_ones_refused():
    cfg = read("ansible.cfg")
    assert "StrictHostKeyChecking=accept-new" in cfg
    assert "host_key_checking = False" not in cfg
    assert "interpreter_python = /usr/bin/python3" in cfg


# --- the end-to-end job: the real playbook, twice, on a Debian 13 systemd target ---

E2E = read("ci/e2e.sh")
TARGET = read("ci/target.Dockerfile")
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
_job = CI[CI.index("\n  ansible-e2e:") + 1 :]
_next = re.search(r"\n  [A-Za-z0-9_-]+:\n", _job)
E2E_JOB = _job[: _next.start()] if _next else _job  # up to the next top-level job key


def test_the_e2e_job_runs_the_real_files_with_pinned_actions():
    assert "bash ansible/ci/e2e.sh" in E2E_JOB
    assert "pip install --require-hashes -r .github/ci/ansible-requirements.txt" in E2E_JOB
    assert E2E_JOB.count("persist-credentials: false") == 1
    assert "contents: read" in E2E_JOB
    assert not re.search(r"uses: [^@\s]+@(?![0-9a-f]{40}\b)", E2E_JOB)  # every action by full SHA
    # The inventory script rejects loopback: the target is reached on its bridge address.
    assert "127.0.0.1" not in E2E_JOB and "FLEET_HOMELAB_WORKERS=" in E2E_JOB
    assert "--privileged" in E2E_JOB  # systemd as PID 1, nftables: see the comment in the job
    assert "ansible-lint" not in E2E_JOB  # the slice stops at this job's end


def test_the_e2e_target_is_debian_13_with_systemd_and_a_pinned_digest():
    assert re.search(r"^FROM debian:trixie@sha256:[0-9a-f]{64}$", TARGET, re.MULTILINE)
    for pkg in ("systemd", "systemd-sysv", "openssh-server", "python3", "sudo"):
        assert pkg in TARGET
    assert 'CMD ["/sbin/init"]' in TARGET
    assert "NOPASSWD:ALL" in TARGET
    assert (
        "ssh-ed25519" not in TARGET and "PRIVATE KEY" not in TARGET
    )  # the key arrives at run time
    # The checks job's hadolint and Trivy fail on these unless the exceptions are written down.
    assert "# hadolint ignore=DL3008" in TARGET
    trivyignore = (ROOT / ".trivyignore.yaml").read_text(encoding="utf-8")
    assert "DS-0002" in trivyignore and "ansible/ci/target.Dockerfile" in trivyignore
    assert "TRIVY_IGNOREFILE: .trivyignore.yaml" in CI


def test_the_e2e_runs_the_playbook_twice_through_the_judges():
    assert E2E.count("ansible-playbook site.yml") == 1
    main = E2E[E2E.index("\nmain() {") :]
    assert main.count("\n  play\n") == 2
    assert main.index("judge_recap run1") < main.index("judge_recap run2") < main.index("sleep 15")
    assert main.index("sleep 15") < main.index("judge_service") < main.index("judge_journal")
    assert "rc=${PIPESTATUS[0]}" in E2E  # the playbook's own exit code, not tee's


def test_the_e2e_uses_only_dummy_inputs_and_the_maintainers_config():
    assert 'export ANSIBLE_CONFIG="$PWD/ansible.cfg"' in E2E
    assert "https://broker.invalid" in E2E  # the worker backs off and retries, it does not exit
    assert "set -euo pipefail" in E2E
    assert not re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", E2E + TARGET)
    assert (
        "not-a-secret" not in E2E and "$(date +%s)" in E2E
    )  # the dummy token is built at run time


# The judging itself: the functions of e2e.sh, sourced without running the job, fed canned output. `bash` may be
# WSL's, which cannot read a Windows path: a relative script path, with ansible/ as the working directory.

needs_bash = pytest.mark.skipif(gitbash.BASH is None, reason="needs Git Bash (not WSL's bash)")


def judge(fn: str, *args: str) -> subprocess.CompletedProcess:
    # The script goes in on stdin as bytes: WSL's bash mangles empty and multi-line arguments, and text mode
    # would turn \n into \r\n on Windows.
    script = "source ci/e2e.sh && " + " ".join(shlex.quote(a) for a in (fn, *args)) + "\n"
    return subprocess.run(
        [gitbash.BASH, "-s"],
        check=False,
        input=script.encode(),
        cwd=ANSIBLE,
        capture_output=True,
        timeout=30,
    )


def recap(changed=0, unreachable=0, failed=0, skipped=2, rescued=0, ignored=0) -> str:
    return (
        f"fleet-hl-1                 : ok=41   changed={changed}    unreachable={unreachable}    "
        f"failed={failed}    skipped={skipped}    rescued={rescued}    ignored={ignored}   "
    )


@needs_bash
def test_sourcing_e2e_defines_the_judges_and_does_not_run_the_job():
    out = judge("type", "judge_recap")
    assert out.returncode == 0, out.stderr


@needs_bash
@pytest.mark.parametrize(
    "run,line",
    [("run1", recap(changed=12)), ("run1", recap(changed=0)), ("run2", recap())],
)
def test_a_clean_recap_passes(run, line):
    out = judge("judge_recap", run, "0", line)
    assert out.returncode == 0, out.stdout + out.stderr


@needs_bash
@pytest.mark.parametrize("run", ["run1", "run2"])
@pytest.mark.parametrize(
    "line",
    [
        recap(failed=1),
        recap(unreachable=1),
        recap(ignored=1),
        recap(rescued=1),
        "",  # no recap line at all (the play died before the recap)
        "fleet-hl-2 : ok=41 changed=0 unreachable=0 failed=0 skipped=2 rescued=0 ignored=0",
    ],
)
def test_a_bad_recap_fails_both_runs(run, line):
    assert judge("judge_recap", run, "0", line).returncode != 0


@needs_bash
def test_the_second_run_must_change_nothing_the_first_may():
    assert judge("judge_recap", "run2", "0", recap(changed=3)).returncode != 0
    assert judge("judge_recap", "run1", "0", recap(changed=3)).returncode == 0


@needs_bash
@pytest.mark.parametrize("run", ["run1", "run2"])
def test_a_nonzero_playbook_exit_code_fails_even_with_a_clean_recap(run):
    assert judge("judge_recap", run, "2", recap()).returncode != 0


@needs_bash
def test_an_unknown_run_label_fails():
    assert judge("judge_recap", "run3", "0", recap()).returncode != 0


@needs_bash
def test_a_running_worker_that_never_restarted_passes():
    assert judge("judge_service", "ActiveState=active\nNRestarts=0").returncode == 0


@needs_bash
@pytest.mark.parametrize(
    "state",
    [
        "ActiveState=activating\nNRestarts=0",
        "ActiveState=failed\nNRestarts=0",
        "ActiveState=active\nNRestarts=1",
        "ActiveState=inactive\nNRestarts=3",
        "",
    ],
)
def test_a_worker_that_is_not_active_or_restarted_fails(state):
    assert judge("judge_service", state).returncode != 0


@needs_bash
def test_the_journal_must_show_the_worker_started():
    assert judge("judge_journal", "x\nINFO worker started id=fleet-hl-1").returncode == 0
    assert judge("judge_journal", "Started fleet-worker.service").returncode != 0
    assert judge("judge_journal", "").returncode != 0
