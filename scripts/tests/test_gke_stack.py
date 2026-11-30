"""infra/gcp/gke (ADR 0035): the per-session Autopilot cluster's decisions, checked as text (stdlib tests).

`terraform validate` and tflint check the syntax; these guard what the plan review would otherwise have to catch.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STACK = ROOT / "infra" / "gcp" / "gke"
MAIN = (STACK / "main.tf").read_text(encoding="utf-8")
VERSIONS = (STACK / "versions.tf").read_text(encoding="utf-8")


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


CLUSTER = live(block(MAIN, 'resource "google_container_cluster" "fleet"'))


def test_its_own_state_key_never_the_broker_stacks():
    key = re.search(r'key\s*=\s*"([^"]+)"', VERSIONS).group(1)
    assert key == "gcp/gke/terraform.tfstate"
    fleet = (ROOT / "infra" / "gcp" / "fleet" / "versions.tf").read_text(encoding="utf-8")
    assert key not in fleet  # a destroy here can never reach the broker's state


def test_an_autopilot_cluster_that_terraform_may_destroy():
    assert re.search(r"enable_autopilot\s*=\s*true", CLUSTER)
    assert re.search(r"deletion_protection\s*=\s*false", CLUSTER)  # destroyed after every session


def test_the_stable_channel_keda_is_tested_on():
    assert re.search(r'channel\s*=\s*"STABLE"', live(block(CLUSTER, "release_channel")))


def test_the_control_plane_is_reached_only_through_its_iam_checked_dns_endpoint():
    endpoints = block(CLUSTER, "control_plane_endpoints_config")
    assert re.search(r"enabled\s*=\s*false", block(endpoints, "ip_endpoints_config"))
    dns = block(endpoints, "dns_endpoint_config")
    assert re.search(r"allow_external_traffic\s*=\s*true", dns)
    assert re.search(
        r"enable_k8s_tokens_via_dns\s*=\s*false", dns
    )  # IAM only: no Kubernetes tokens there
    assert re.search(r"enable_k8s_certs_via_dns\s*=\s*false", dns)  # and no client certificates
    assert (
        "master_authorized_networks_config" not in CLUSTER
    )  # no IP allowlist: there is no IP endpoint


def test_destroying_the_stack_leaves_the_api_on():
    api = live(block(MAIN, 'resource "google_project_service" "container"'))
    assert '"container.googleapis.com"' in api
    assert re.search(r"disable_on_destroy\s*=\s*false", api)


def test_nothing_project_specific_is_committed():
    provider = live(block(VERSIONS, 'provider "google"'))
    assert re.search(
        r"^\s*project\s*=\s*var\.project_id\s*$", provider, re.MULTILINE
    )  # from TF_VAR_project_id
    for path in STACK.glob("*.tf"):
        text = live(path.read_text(encoding="utf-8"))
        # the only quoted "project" is the label every stack carries, never an ID
        assert set(re.findall(r'project\s*=\s*"([^"]*)"', text)) <= {"gpu-fleet"}, path.name
        assert not re.search(r"\b\d{10,}\b", text), f"{path.name}: looks like a project number"


PWSH = shutil.which("pwsh")


@pytest.mark.skipif(PWSH is None, reason="PowerShell 7 is not installed")
@pytest.mark.parametrize(
    "arguments",
    ["destroy -auto-approve", "destroy -auto-approve=true", "apply -destroy -auto-approve"],
)
def test_the_wrapper_refuses_an_unprompted_destroy(arguments):
    proc = subprocess.run(
        [
            PWSH,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f"& '{ROOT / 'scripts' / 'tf-gke.ps1'}' {arguments}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "refuses destroy -auto-approve" in proc.stderr


def test_the_nodes_run_as_their_own_minimal_service_account():
    sa = live(block(MAIN, 'resource "google_service_account" "nodes"'))
    binding = live(block(MAIN, 'resource "google_project_iam_member" "nodes"'))
    assert re.search(r'role\s*=\s*"roles/container\.defaultNodeServiceAccount"', binding)
    assert "google_service_account.nodes.email" in binding
    assert sa  # the account exists in this stack
    # the only roles this stack grants: nothing broader can creep in beside them
    assert sorted(re.findall(r'role\s*=\s*"([^"]+)"', live(MAIN))) == [
        "roles/artifactregistry.reader",
        "roles/container.defaultNodeServiceAccount",
    ]
    assert (
        len(re.findall(r'resource "google_project_iam_member"', MAIN)) == 1
    )  # one project-wide grant only
    defaults = block(block(CLUSTER, "cluster_autoscaling"), "auto_provisioning_defaults")
    assert re.search(r"service_account\s*=\s*google_service_account\.nodes\.email", defaults)
    # granted before the cluster creates nodes that use it
    assert re.search(r"depends_on\s*=\s*\[[^\]]*google_project_iam_member\.nodes", CLUSTER)


def test_the_nodes_can_pull_from_the_fleet_repository_only():
    # roles/container.defaultNodeServiceAccount has no Artifact Registry permission: without this the worker pods
    # sit in ImagePullBackOff. Granted on the one repository, never on the project.
    pull = live(
        block(MAIN, 'resource "google_artifact_registry_repository_iam_member" "nodes_pull"')
    )
    assert re.search(r'repository\s*=\s*"fleet"', pull)
    assert re.search(r'role\s*=\s*"roles/artifactregistry\.reader"', pull)
    assert "google_service_account.nodes.email" in pull
    fleet_main = (ROOT / "infra" / "gcp" / "fleet" / "main.tf").read_text(encoding="utf-8")
    assert re.search(
        r'repository_id\s*=\s*"fleet"', fleet_main
    )  # the repository the broker stack owns
    assert re.search(
        r"depends_on\s*=\s*\[[^\]]*google_artifact_registry_repository_iam_member\.nodes_pull",
        CLUSTER,
    )
