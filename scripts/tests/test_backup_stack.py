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
    assert re.search(r"count\s*=\s*var\.backup_enabled", CT)
    assert re.search(r'variable "backup_ipv4".*?default\s*=\s*null', VARS, re.DOTALL)


# --- the firewall ---

FW_OPTS = block(CT_TF, 'resource "proxmox_virtual_environment_firewall_options" "backup"')
FW_RULES = block(CT_TF, 'resource "proxmox_virtual_environment_firewall_rules" "backup"')


def test_default_deny_in_and_only_ssh_from_the_pcs_address():
    assert re.search(r'input_policy\s*=\s*"DROP"', FW_OPTS)
    assert re.search(r"enabled\s*=\s*true", FW_OPTS)
    accepts = [
        b
        for b in re.findall(r"\brule\s*\{[^}]*\}", FW_RULES)
        if '"ACCEPT"' in b and re.search(r'type\s*=\s*"in"', b)
    ]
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


def test_own_state_key_and_no_project_or_bucket_name_committed():
    versions = read(GCS / "versions.tf")
    assert re.search(r'key\s*=\s*"gcp/backup/terraform.tfstate"', versions)
    variables = live(read(GCS / "variables.tf"))
    assert "default" not in block(variables, 'variable "bucket_name"')
    assert "default" not in block(variables, 'variable "project_id"')


# --- review round: infra-reviewer findings ---

RUNBOOK = read(ROOT / "docs" / "runbook.md")
ADR = read(next((ROOT / "docs" / "adr").glob("0060-*.md")))
BACKUP_RUNBOOK = RUNBOOK[RUNBOOK.index("## Review backups") : RUNBOOK.index("## Segmenter")]


def test_the_worker_drops_come_before_the_accept_because_proxmox_takes_the_first_match():
    # A /24 source would otherwise admit fleet-hl-1/2 at the ACCEPT before the DROPs were reached.
    ssh_accept = re.search(r'dport\s*=\s*"22"', FW_RULES).start()
    assert FW_RULES.index('dynamic "rule"') < ssh_accept
    assert (
        "first rule that matches" in read(HOMELAB / "backup.tf").lower()
    )  # the comment says why, and says it correctly
    assert "later rule" not in read(HOMELAB / "backup.tf").lower()


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("192.0.2.9", True),
        ("192.0.2.9/32", True),
        ("192.0.2.0/24", False),
        ("192.0.2.9/31", False),
        ("0.0.0.0/0", False),
    ],
)
def test_the_allowed_source_is_one_address(value, ok):
    body = block(VARS, 'variable "backup_allowed_source"')
    pattern = re.search(r'regex\("((?:[^"\\]|\\.)*)"', body).group(1).replace("\\\\", "\\")
    assert bool(re.match(pattern, value)) is ok
    assert "single" in body.lower() or "one address" in body.lower()


def test_backup_enabled_is_a_committed_flag_not_derived_from_a_vault_value():
    body = block(VARS, 'variable "backup_enabled"')
    assert re.search(r"type\s*=\s*bool", body) and re.search(r"default\s*=\s*false", body)
    assert "locals" not in CT_TF  # no local derived from backup_ipv4
    assert "FLEET_HOMELAB_BACKUP" not in read(ROOT / "docs" / "runbook.md")
    assert "var.backup_ipv4 != null" in CT  # enabled with no address is an error, not a destroy
    assert "var.backup_allowed_source != null" in CT


def test_the_sftp_user_is_not_a_debian_system_account():
    defaults = read(ROLE / "defaults" / "main.yml")
    assert re.search(r"^backup_sftp_user:\s*restic-sftp\s*$", defaults, re.MULTILINE)
    assert re.search(r"^backup_sftp_gid:\s*1000\s*$", defaults, re.MULTILINE)
    assert re.search(r"^backup_sftp_uid:\s*1000\s*$", defaults, re.MULTILINE)
    group = next(b for b in re.split(r"\n(?=- name: )", TASKS) if "ansible.builtin.group" in b)
    assert 'gid: "{{ backup_sftp_gid }}"' in group and "{{ backup_sftp_user }}" in group
    user = next(b for b in re.split(r"\n(?=- name: )", TASKS) if "ansible.builtin.user" in b)
    assert 'group: "{{ backup_sftp_user }}"' in user
    assert "101000" in BACKUP_RUNBOOK and "restic-sftp@" in BACKUP_RUNBOOK
    assert "sftp:backup@" not in BACKUP_RUNBOOK and " backup@<" not in BACKUP_RUNBOOK


def test_the_container_drops_output_except_dns_and_apt():
    assert re.search(r'output_policy\s*=\s*"DROP"', FW_OPTS)
    outs = [
        re.sub(r"\s+", " ", b) for b in re.findall(r"\brule\s*\{[^}]*\}", FW_RULES) if '"out"' in b
    ]
    lan_drop = [o for o in outs if 'action = "DROP"' in o]  # the one LAN drop, tested separately
    outs = [o for o in outs if o not in lan_drop]
    assert len(lan_drop) == 1 and outs and all('action = "ACCEPT"' in o for o in outs)
    ports = sorted(re.search(r'dport = "(\d+)"', o).group(1) for o in outs)
    assert ports == ["443", "53", "53", "80"]
    dns = [o for o in outs if 'dport = "53"' in o]
    assert {re.search(r'proto = "(\w+)"', o).group(1) for o in dns} == {"udp", "tcp"}
    assert all("dest = var.ipv4_gateway" in o for o in dns)  # the resolver the container is given


def test_ipv6_is_off_in_the_container_so_slaac_adds_no_address():
    assert "ipv6" not in CT  # no ipv6 block asking for dhcp or auto
    sysctl = read(ROLE / "templates" / "sysctl-no-ipv6.conf.j2")
    for key in ("all", "default"):
        assert f"net.ipv6.conf.{key}.disable_ipv6 = 1" in sysctl
    assert "sysctl-no-ipv6.conf.j2" in TASKS and "notify: Apply sysctl" in TASKS
    assert "sysctl -p " in read(ROLE / "handlers" / "main.yml")


def test_the_effective_sshd_config_is_asserted_not_just_parsed():
    assert "sshd -T -C user={{ backup_sftp_user }}" in TASKS
    check = TASKS[TASKS.index("sshd -T -C") :]
    assert "forcecommand internal-sftp" in check and "chrootdirectory /srv/backup" in check
    assert TASKS.index("/usr/sbin/sshd -t") < TASKS.index("sshd -T -C")
    assert "ansible.builtin.assert" in check


# --- the GCS writer: a service account, impersonated, on this bucket only ---

IAM_TF = BUCKET_TF


def SA():
    return block(IAM_TF, 'resource "google_service_account" "writer"')


def BUCKET_IAM():
    return block(IAM_TF, 'resource "google_storage_bucket_iam_member" "writer"')


def IMPERSONATE():
    return block(IAM_TF, 'resource "google_service_account_iam_member" "maintainer_impersonates"')


def test_the_writer_is_a_service_account_with_objectUser_on_this_bucket_only():
    assert '"fleet-backup-writer"' in SA()
    assert re.search(r'role\s*=\s*"roles/storage\.objectUser"', BUCKET_IAM())
    assert "google_storage_bucket.backup.name" in BUCKET_IAM()
    assert "google_service_account.writer.email" in BUCKET_IAM()
    for forbidden in (
        "roles/storage.admin",
        "objectAdmin",
        "legacyBucketOwner",
        "roles/owner",
        "roles/editor",
    ):
        assert forbidden not in IAM_TF
    # additive members only: a binding or policy resource would replace everyone else's access
    assert "google_storage_bucket_iam_binding" not in IAM_TF and "_iam_policy" not in IAM_TF
    assert "google_project_iam" not in IAM_TF  # nothing at project level


def test_the_maintainer_may_impersonate_the_writer_and_no_key_exists():
    assert "roles/iam.serviceAccountTokenCreator" in IMPERSONATE()
    assert "var.maintainer_member" in IMPERSONATE()
    assert "google_service_account_key" not in IAM_TF
    var = block(live(read(GCS / "variables.tf")), 'variable "maintainer_member"')
    assert "default" not in var and "validation" in var  # the identity stays out of git


def test_the_pc_impersonates_the_writer_and_the_docs_say_so():
    assert "--impersonate-service-account=" in BACKUP_RUNBOOK
    assert "fleet-backup-writer" in BACKUP_RUNBOOK
    assert "storage.objectUser" in ADR and "noncurrent" in ADR and "soft delete" in ADR.lower()
    assert "writer_service_account" in read(GCS / "outputs.tf")


# --- the other findings in the ADR and the runbook ---


def test_the_firewall_is_verified_by_a_drill_and_a_check_script():
    assert "check-homelab-firewall.ps1" in BACKUP_RUNBOOK
    assert "nc -zw3" in BACKUP_RUNBOOK and "fleet-hl-1" in BACKUP_RUNBOOK
    assert "Last firewall drill: never" in BACKUP_RUNBOOK
    assert "Datacenter firewall" in ADR or "datacenter firewall" in ADR


def test_the_tailscale_subnet_router_caveat_is_a_stated_trade_off():
    assert "subnet router" in ADR and "SNAT" in ADR
    assert "direct LAN" in BACKUP_RUNBOOK


def test_the_shared_task_xml_builder_is_noted_in_the_adr():
    assert "New-FleetTaskXml" in ADR and "ScheduledTaskXml.psm1" in ADR
    assert "duplicat" not in ADR.lower()


# --- infra re-review round (ADR 0060) ---
def test_the_audit_token_acl_is_on_the_token_not_the_user_and_not_inherited():
    rb = read(ROOT / "docs" / "runbook.md")
    assert "--privsep 1" in rb and "--privsep 0" not in rb
    assert re.search(
        r"pveum acl modify / --roles FleetFirewallRead --tokens 'audit@pve!fw' --propagate 0", rb
    )
    assert "--users audit@pve" not in rb
    assert "Sys.Audit on `/` propagates" in rb


def test_the_gcs_comment_and_adr_do_not_claim_impersonation_protects_against_a_stolen_adc_file():
    tf = read(GCS / "main.tf")
    adr = read(next((ROOT / "docs" / "adr").glob("0060-*.md")))
    assert "a stolen refresh token would be the whole" not in tf
    assert "source_credentials" in tf and "narrows what restic does" in tf
    assert "narrows what restic does" in adr and "source_credentials" in adr
    assert "Maintainer's decision (2026-12-04): (a)." in adr
    assert "serviceAccountTokenCreator" in adr.split("Maintainer's decision (2026-12-04)")[1]


def test_backup_enabled_is_off_until_the_runbook_flips_it_in_a_reviewed_pr():
    assert re.search(r"default\s*=\s*false", block(VARS, 'variable "backup_enabled"'))
    rb = read(ROOT / "docs" / "runbook.md")
    assert "backup_enabled = true" in rb and "only creates" in rb


def test_the_sysctl_handler_loads_only_our_file():
    h = read(ROLE / "handlers" / "main.yml")
    assert "sysctl -p /etc/sysctl.d/60-no-ipv6.conf" in h and "--system" not in h


def test_egress_cannot_reach_the_lan_but_dns_to_the_router_still_can():
    rules = [
        re.sub(r"\s+", " ", b)
        for b in re.findall(r"\brule\s*\{[^}]*\}", FW_RULES)
        if 'type = "out"' in re.sub(r"\s+", " ", b)
    ]
    idx = {
        c: i
        for i, r in enumerate(rules)
        for c in ("DNS over tcp", "LAN", "apt over http")
        if f'comment = "{c}' in r
    }
    drop = [r for r in rules if '"DROP"' in r]
    assert (
        len(drop) == 1
        and "dest = coalesce(var.lan_cidr, cidrsubnet(var.backup_ipv4, 0, 0))" in drop[0]
    )
    assert idx["DNS over tcp"] < rules.index(drop[0]) < idx["apt over http"]
    assert 'variable "lan_cidr"' in VARS


def _var_block(name):
    return re.sub(r"\s+", " ", VARS.split(f'variable "{name}"')[1].split("\nvariable ")[0])


def test_the_lan_fallback_cannot_shrink_to_the_container_alone():
    # cidrsubnet("x.y.z.50/32", 0, 0) is x.y.z.50/32: a /32 backup_ipv4 would make the LAN DROP cover only the
    # container itself and leave the 80/443 accepts open to the whole LAN.
    assert 'tonumber(split("/", var.backup_ipv4)[1]) <= 30' in _var_block("backup_ipv4")


def test_lan_cidr_must_be_a_network_address_not_a_host():
    assert "cidrsubnet(var.lan_cidr, 0, 0) == var.lan_cidr" in _var_block("lan_cidr")


def test_runbook_lists_the_audit_token_commands_in_the_order_they_must_run():
    rb = (ROOT / "docs" / "runbook.md").read_text(encoding="utf-8")
    assert rb.index("pveum user token add audit@pve fw") < rb.index(
        "pveum acl modify / --roles FleetFirewallRead"
    )


def test_runbook_says_to_rebase_before_planning_the_homelab_from_an_older_branch():
    rb = " ".join((ROOT / "docs" / "runbook.md").read_text(encoding="utf-8").split())
    assert "a plan that destroys the backup container" in rb
