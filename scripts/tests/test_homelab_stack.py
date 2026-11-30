"""infra/homelab (ADR 0036): the Proxmox worker VMs' decisions, checked as text (stdlib tests).

`terraform validate` and tflint check the syntax; these guard what the plan review would otherwise have to catch:
API-only access, a token that cannot be root's, no LAN addresses in the repository, and a least-privilege role.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STACK = ROOT / "infra" / "homelab"
MAIN = (STACK / "main.tf").read_text(encoding="utf-8")
VERSIONS = (STACK / "versions.tf").read_text(encoding="utf-8")
VARIABLES = (STACK / "variables.tf").read_text(encoding="utf-8")
BOOTSTRAP = (STACK / "bootstrap.sh").read_text(encoding="utf-8")


def block(text: str, header: str) -> str:
    """The body of the first block whose header line starts with `header`, braces balanced."""
    start = text.index(header)
    depth, i = 0, text.index("{", start)
    for j in range(i, len(text)):
        depth += {"{": 1, "}": -1}.get(text[j], 0)
        if depth == 0:
            return text[i : j + 1]
    raise AssertionError(f"unbalanced block {header}")


def live(text: str) -> str:
    """The text without comments, so a commented-out setting does not count."""
    return re.sub(r"#.*", "", text)


VM = live(block(MAIN, 'resource "proxmox_virtual_environment_vm" "worker"'))
PROVIDER = live(block(VERSIONS, 'provider "proxmox"'))
ALL_TF = live("".join(p.read_text(encoding="utf-8") for p in STACK.glob("*.tf")))


def test_its_own_state_key():
    key = re.search(r'key\s*=\s*"([^"]+)"', VERSIONS).group(1)
    assert key == "homelab/fleet/terraform.tfstate"


def test_the_provider_is_bpg_pinned_to_patch_releases():
    assert re.search(r'source\s*=\s*"bpg/proxmox"', VERSIONS)
    assert re.search(r'version\s*=\s*"~> 0\.\d+\.\d+"', VERSIONS), (
        "pre-1.0: minor releases may break"
    )


def test_api_only_no_ssh_to_the_host():
    # An ssh block would let the provider log in to the Proxmox host itself (ADR 0036).
    assert not re.search(r"\bssh\s*\{", PROVIDER)
    assert "api_token = var.proxmox_api_token" in PROVIDER


@pytest.mark.parametrize(
    "resource",
    [
        "proxmox_virtual_environment_file",
        "proxmox_virtual_environment_download_file",
        "proxmox_download_file",
    ],
)
def test_no_uploads_or_downloads(resource):
    # Uploads (snippets) need SSH to the host; downloads need Sys.Modify. The image is downloaded by hand.
    assert f'"{resource}"' not in ALL_TF
    assert "user_data_file_id" not in ALL_TF


def test_tls_is_verified_unless_decided_otherwise():
    default = re.search(
        r'variable "proxmox_insecure".*?default\s*=\s*(\w+)', VARIABLES, re.DOTALL
    ).group(1)
    assert default == "false"


def token_pattern() -> str:
    body = block(VARIABLES, 'variable "proxmox_api_token"')
    regex = re.search(r'can\(regex\("(.+?)", var\.proxmox_api_token\)\)', body).group(1)
    return regex.replace("\\\\", "\\")


@pytest.mark.parametrize(
    ("token", "ok"),
    [
        ("terraform@pve!tf=0123abcd-0123-0123-0123-0123456789ab", True),
        ("root@pam!tf=0123abcd-0123-0123-0123-0123456789ab", False),
        ("terraform@pam!tf=0123abcd-0123-0123-0123-0123456789ab", False),
        ("terraform@pve!tf=", False),
    ],
)
def test_only_the_terraform_users_token_is_accepted(token, ok):
    assert bool(re.fullmatch(token_pattern(), token)) is ok
    assert "sensitive   = true" in block(VARIABLES, 'variable "proxmox_api_token"')


def test_no_lan_address_or_host_is_committed():
    # The endpoint, the addresses and the gateway come from the vault (tf-homelab.ps1).
    docs = [STACK / "README.md", ROOT / "docs" / "adr" / "0036-homelab-workers-on-proxmox.md"]
    for path in [
        *STACK.glob("*.tf"),
        STACK / "bootstrap.sh",
        ROOT / "scripts" / "tf-homelab.ps1",
        *docs,
    ]:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", text), path.name
        # A concrete API URL; placeholders (<host>) and the validation regex ([^/]+) are fine.
        assert not re.search(r"https://[A-Za-z0-9.-]+:8006", text), path.name


def test_two_vms_in_the_pool_on_local_lvm():
    assert re.findall(r"vm_id\s*=\s*(\d+)", MAIN) == ["810", "811"]
    assert "pool_id     = var.pool_id" in VM
    assert re.search(r'variable "datastore_id".*?default\s*=\s*"local-lvm"', VARIABLES, re.DOTALL)
    assert VM.count("datastore_id = var.datastore_id") == 2  # the disk and the cloud-init drive


def test_no_agent_wait_and_a_destroy_can_stop_the_vm():
    # The cloud image has no guest agent: enabled, the provider would wait for it after every start.
    assert re.search(r"agent\s*\{\s*enabled\s*=\s*false\s*\}", VM)
    assert re.search(r"stop_on_destroy\s*=\s*true", VM)


def test_the_disk_boots_from_the_imported_image():
    disk = block(VM, "disk {")
    assert "import_from  = var.image_file_id" in disk
    assert 'interface    = "scsi0"' in disk
    assert re.search(r'boot_order\s*=\s*\["scsi0"\]', VM)


def test_cloud_init_sets_the_key_and_no_password():
    account = block(VM, "user_account {")
    assert 'username = "ansible"' in account
    assert "var.ssh_public_key" in account
    assert "password" not in account


def test_the_disk_is_left_out_of_backups_and_cloud_init_is_pinned():
    assert "backup = false" in block(
        VM, "disk {"
    )  # cattle; and the disk holds the token's env file
    assert 'interface    = "ide2"' in block(VM, "initialization {")


def test_cloud_init_gives_the_static_address_a_dns_server():
    # Without it the VMs could not resolve the mirrors and the first apt refresh hung (2026-11-30).
    assert "servers = [var.ipv4_gateway]" in block(VM, "dns {")


# --- bootstrap.sh: the token's role ---

VM_PRIVS = set(re.search(r'VM_PRIVS="([^"]+)"', BOOTSTRAP).group(1).split(","))
GRANTS = re.findall(r'pveum acl modify "?([^" ]+)"? --roles (\S+)', BOOTSTRAP)


def test_the_role_has_no_host_user_or_permission_privileges():
    risky = {
        p
        for p in VM_PRIVS
        if p.split(".")[0] in {"Sys", "Permissions", "User", "Realm", "Group", "Mapping"}
    }
    assert not risky
    assert not VM_PRIVS & {
        "Pool.Allocate",
        "Datastore.Allocate",
        "Datastore.AllocateTemplate",
        "SDN.Allocate",
    }
    assert not {p for p in VM_PRIVS if p.startswith("VM.GuestAgent")}


def test_grants_only_on_the_pool_two_storages_and_the_bridge():
    assert sorted(GRANTS) == sorted(
        [
            ("/pool/$POOL", "FleetVM"),
            ("/storage/local-lvm", "PVEDatastoreUser"),
            ("/storage/local", "FleetImageRead"),
            ("/sdn/zones/localnetwork/vmbr0", "PVESDNUser"),
        ]
    )
    assert "role FleetImageRead Datastore.Audit" in BOOTSTRAP


def test_tls_is_verified_and_at_least_1_3():
    assert re.search(r'min_tls\s*=\s*"1\.3"', PROVIDER)


def test_the_token_expires():
    assert re.search(r"--expire \"\$\(date -d '\+1 year' \+%s\)\"", BOOTSTRAP)


def test_the_token_is_privilege_separated_and_granted_too():
    assert "--privsep 1" in BOOTSTRAP
    assert 'grant_all --tokens "$USER_ID!$TOKEN_ID"' in BOOTSTRAP
    assert 'grant_all --users "$USER_ID"' in BOOTSTRAP


def test_bootstrap_stops_on_errors():
    assert "set -euo pipefail" in BOOTSTRAP


RENEW = (STACK / "cert-renew.sh").read_text(encoding="utf-8")


def test_cert_renewal_runs_weekly_and_restarts_only_on_a_new_cert():
    assert "set -euo pipefail" in RENEW
    assert "OnCalendar=weekly" in RENEW and "Persistent=true" in RENEW
    # pveproxy restarts only when the certificate changed.
    assert RENEW.index('if [[ $new == "$(cat "$DIR/installed.sha256"') < RENEW.index(
        "pvenode cert set"
    )
    assert 'install -d -m 0700 "$DIR"' in RENEW  # the private key's directory is root-only
    # A mismatched pair would stop pveproxy at the restart: checked first.
    assert RENEW.index("openssl pkey -pubout") < RENEW.index("pvenode cert set")
    # Installs from the file itself, never $0 (through a pipe, $0 is bash).
    assert 'install -m 0755 "$src" "$TARGET"' in RENEW and '"$0" "$TARGET"' not in RENEW
    assert not re.search(
        r"[a-z0-9-]+\.ts\.net\b", RENEW.replace("*.ts.net", "")
    )  # no tailnet name committed


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_cert_renewal_parses():
    subprocess.run(["bash", "-n", "cert-renew.sh"], check=True, timeout=30, cwd=STACK)


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_bootstrap_parses():
    # A relative path: `bash` may be WSL's, which cannot read a Windows path given as an argument.
    subprocess.run(["bash", "-n", "bootstrap.sh"], check=True, timeout=30, cwd=STACK)
