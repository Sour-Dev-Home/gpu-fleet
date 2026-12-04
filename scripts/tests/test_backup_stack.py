"""The review-backup infrastructure (ADR 0060), checked as text: the SFTP-only container on Proxmox, its firewall, the
token that must stay unable to touch the data pool, the sshd chroot role, and the private GCS bucket for the
small files. `terraform validate` and ansible-lint run in CI; these pin the decisions a linter cannot know."""

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOMELAB = ROOT / "infra" / "homelab"
GCS = ROOT / "infra" / "gcp" / "backup"
ROLE = ROOT / "ansible" / "roles" / "backup_sftp"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def live(text: str) -> str:
    return re.sub(r"#.*", "", text)


def block(text: str, header: str) -> str:
    start = text.index(header)
    depth, i = 0, text.index("{", start)
    for j in range(i, len(text)):
        depth += {"{": 1, "}": -1}.get(text[j], 0)
        if depth == 0:
            return text[i : j + 1]
    raise AssertionError(f"unbalanced block {header}")


CT_TF = live(read(HOMELAB / "backup.tf"))
CT = block(CT_TF, 'resource "proxmox_virtual_environment_container" "backup"')
VARS = read(HOMELAB / "variables.tf")
BOOTSTRAP = read(HOMELAB / "bootstrap.sh")


# --- the container ---


def test_the_container_is_unprivileged_and_never_on_the_data_pool():
    assert re.search(r"unprivileged\s*=\s*true", CT)
    assert re.search(r"datastore_id\s*=\s*var\.datastore_id", block(CT, "disk {"))  # local-lvm
    assert "tank" not in CT_TF.lower().replace(
        "var.", ""
    )  # the dataset is a console step, not Terraform


def test_the_dataset_is_bind_mounted_by_hand_so_terraform_has_no_mount_point():
    # Only root@pam may create a bind mount (a token cannot): the runbook does `pct set`, Terraform ignores it.
    assert "mount_point {" not in CT
    assert re.search(r"ignore_changes\s*=\s*\[\s*mount_point\s*\]", CT)


def test_the_container_has_the_key_only_root_login_for_ansible_and_no_password():
    account = block(CT, "user_account {")
    assert "var.ssh_public_key" in account
    assert "password" not in account


def test_a_small_rootfs_in_the_fleet_pool_with_its_nic_firewalled():
    assert re.search(r"size\s*=\s*([1-4])\b", block(CT, "disk {"))
    assert (
        "pool_id" in CT and "var.pool_id" in CT
    )  # in the pool the token already manages: no new ACL
    nic = block(CT, "network_interface {")
    assert "firewall" in nic and re.search(r"firewall\s*=\s*true", nic)
    assert "bridge" in nic and "vmbr0" in nic


def test_the_container_is_optional_until_its_addresses_are_in_the_vault():
    assert re.search(r"count\s*=\s*local\.backup_enabled", CT)
    assert re.search(r'variable "backup_ipv4".*?default\s*=\s*null', VARS, re.DOTALL)


# --- the firewall ---

FW_OPTS = block(CT_TF, 'resource "proxmox_virtual_environment_firewall_options" "backup"')
FW_RULES = block(CT_TF, 'resource "proxmox_virtual_environment_firewall_rules" "backup"')


def test_default_deny_in_and_only_ssh_from_the_pcs_address():
    assert re.search(r'input_policy\s*=\s*"DROP"', FW_OPTS)
    assert re.search(r"enabled\s*=\s*true", FW_OPTS)
    accepts = [b for b in re.findall(r"\brule\s*\{[^}]*\}", FW_RULES) if '"ACCEPT"' in b]
    assert len(accepts) == 1
    only = re.sub(r"\s+", " ", accepts[0])
    assert 'dport = "22"' in only and 'proto = "tcp"' in only and 'type = "in"' in only
    assert "source = var.backup_allowed_source" in only


def test_the_worker_vms_are_dropped_by_name_before_the_default_policy_would():
    dynamic = re.sub(r"\s+", " ", block(FW_RULES, 'dynamic "rule"'))
    assert (
        "for_each = local.vms" in dynamic
    )  # one drop per worker, from the same list the VMs come from
    assert 'action = "DROP"' in dynamic and 'split("/", rule.value.ipv4)[0]' in dynamic
    assert "ACCEPT" not in dynamic


def test_the_source_is_a_validated_variable_not_an_address_in_the_repository():
    body = block(VARS, 'variable "backup_allowed_source"')
    assert "validation" in body
    for path in HOMELAB.glob("*.tf"):
        assert not re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", read(path)), path.name


# --- the token: unchanged, and unable to reach the data pool ---


def test_bootstrap_grants_nothing_on_the_data_pool():
    grants = re.findall(r"pveum acl modify \"?([^\" ]+)\"? --roles", BOOTSTRAP)
    assert all(
        g
        in {"/pool/$POOL", "/storage/local-lvm", "/storage/local", "/sdn/zones/localnetwork/vmbr0"}
        for g in grants
    )
    assert "/storage/tank" not in BOOTSTRAP
    assert "container" in BOOTSTRAP.lower()  # the header says why no new grant is needed


def test_the_wrapper_never_probes_the_vault_for_the_optional_values():
    wrapper = read(ROOT / "scripts" / "tf-homelab.ps1")
    assert "Get-SecretInfo" not in wrapper  # a locked vault would prompt, and the tests would hang
    required = re.search(r"\$SecretNames = @\((.*?)\)", wrapper, re.DOTALL).group(1)
    assert "backup" not in required  # the existing plan keeps working without them


# --- the Ansible role ---

TASKS = read(ROLE / "tasks" / "main.yml")
SSHD = read(ROLE / "templates" / "sshd-backup.conf.j2")


def test_sftp_only_chrooted_key_only_user():
    for line in (
        "Match User {{ backup_sftp_user }}",
        "ChrootDirectory /srv/backup",
        "ForceCommand internal-sftp",
        "PasswordAuthentication no",
        "AuthenticationMethods publickey",
        "AllowTcpForwarding no",
        "X11Forwarding no",
        "PermitTTY no",
    ):
        assert line in SSHD, line
    # The key file is root-owned and outside the chroot, so the user cannot add a key or a shell trick.
    assert "AuthorizedKeysFile /etc/ssh/backup_authorized_keys/%u" in SSHD


def test_the_user_has_no_shell_and_no_password_and_the_chroot_is_root_owned():
    user = next(b for b in re.split(r"\n(?=- name: )", TASKS) if "ansible.builtin.user" in b)
    assert "/usr/sbin/nologin" in user and "password_lock: true" in user
    chroot = next(b for b in re.split(r"\n(?=- name: )", TASKS) if "path: /srv/backup\n" in b)
    assert (
        "owner: root" in chroot and 'mode: "0755"' in chroot
    )  # sshd refuses a chroot the user can write


def test_the_authorized_key_is_restricted_and_must_be_one_ed25519_key():
    assert "restrict " in TASKS
    assert "ssh-ed25519" in TASKS and "assert" in TASKS


def test_sshd_is_checked_before_it_is_reloaded():
    # The handler runs at the end of the play, so a check task after the template fails the run before any reload.
    assert TASKS.index("sshd_config.d/50-backup.conf") < TASKS.index("/usr/sbin/sshd -t")
    assert "flush_handlers" not in TASKS
    assert "notify: Reload ssh" in TASKS


def test_the_playbook_runs_base_then_the_role_against_the_backup_group():
    play = read(ROOT / "ansible" / "backup.yml")
    assert "hosts: backup" in play
    assert play.index("- base") < play.index("- backup_sftp")


# --- the inventory ---

spec = importlib.util.spec_from_file_location(
    "backup_inventory", ROOT / "ansible" / "inventory" / "backup.py"
)
inv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inv)


def test_inventory_is_the_one_lan_address_from_the_environment():
    out = inv.inventory("10.0.0.9")
    assert out["backup"]["hosts"] == ["fleet-backup"]
    assert out["_meta"]["hostvars"]["fleet-backup"] == {
        "ansible_host": "10.0.0.9",
        "ansible_user": "root",
    }


@pytest.mark.parametrize(
    "raw", [None, "", "8.8.8.8", "127.0.0.1", "10.0.0.9; id", "fe80::1", "0.0.0.0"]
)
def test_inventory_refuses_anything_but_a_lan_address(raw):
    with pytest.raises(SystemExit):
        inv.inventory(raw)


# --- the GCS bucket ---

BUCKET_TF = live(read(GCS / "main.tf"))
BUCKET = block(BUCKET_TF, 'resource "google_storage_bucket" "backup"')


def test_the_bucket_is_private_versioned_and_expires_old_versions():
    assert re.search(r"uniform_bucket_level_access\s*=\s*true", BUCKET)
    assert re.search(r'public_access_prevention\s*=\s*"enforced"', BUCKET)
    assert re.search(r"enabled\s*=\s*true", block(BUCKET, "versioning {"))
    rule = block(BUCKET, "lifecycle_rule {")
    assert 'type = "Delete"' in rule.replace("  ", " ") or '"Delete"' in rule
    assert "days_since_noncurrent_time" in rule  # old versions go, live objects never expire
    assert "age " not in rule and "age=" not in rule.replace(" ", "")


def test_the_bucket_cannot_be_destroyed_by_accident_or_emptied_by_terraform():
    assert re.search(r"prevent_destroy\s*=\s*true", BUCKET)
    assert re.search(r"force_destroy\s*=\s*false", BUCKET)


def test_no_service_account_key_and_no_public_iam():
    text = BUCKET_TF + live(read(GCS / "variables.tf"))
    assert "google_service_account_key" not in text
    assert "allUsers" not in text and "allAuthenticatedUsers" not in text
    assert (
        "google_storage_bucket_iam" not in text
    )  # the maintainer's own login (Owner) is the writer


def test_own_state_key_and_no_project_or_bucket_name_committed():
    versions = read(GCS / "versions.tf")
    assert re.search(r'key\s*=\s*"gcp/backup/terraform.tfstate"', versions)
    variables = live(read(GCS / "variables.tf"))
    assert "default" not in block(variables, 'variable "bucket_name"')
    assert "default" not in block(variables, 'variable "project_id"')
