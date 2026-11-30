"""scripts/gke-up.ps1 (ADR 0035): run for real under PowerShell, every external command a recording stand-in.
kind-up.ps1's rules hold here too (tests/test_kind_up.py); these are the GKE ones: the scaler token lives in KEDA's
namespace and KEDA may read Secrets only there; the worker image must be pinned by digest; the cluster must run a
Kubernetes KEDA is tested on; the context name (it holds the project ID) is never printed; the cluster is destroyed
at the end unless -KeepCluster, and never while a load balancer or volume would outlive it."""

import base64
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "gke-up.ps1"
PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(PWSH is None, reason="PowerShell 7 is not installed")

VAULT = {  # fakes, low-entropy on purpose (the secret scanner)
    "FLEET_WORKER_TOKEN_GKE": "fake-gke-worker-" + "w" * 24,
    "FLEET_WORKER_TOKEN_GKE_SCALER": "fake-gke-scaler-" + "s" * 24,
    "FLEET_CLOUD_ADMIN_TOKEN": "fake-admin-" + "a" * 24,
    "FLEET_RESULTS_HOST": "results-test.s3.amazonaws.com",
}
SECRETS = [v for k, v in VAULT.items() if "TOKEN" in k]
URL = "https://broker.example"
PROJECT = "fake-project-123"
CONTEXT = f"gke_{PROJECT}_us-central1_fleet-gke"
IMAGE = "us-central1-docker.pkg.dev/fake-project-123/fleet/worker@sha256:" + "ab" * 32

STAND_INS = r"""
function Write-Call([string]$cmd, $argv, $stdin) {
  $line = [ordered]@{ cmd = $cmd; args = @($argv | ForEach-Object { "$_" }); stdin = "$stdin" } | ConvertTo-Json -Compress
  Add-Content -Path $env:FLEET_TEST_LOG -Value $line
  $global:LASTEXITCODE = 0
}
function gcloud { Write-Call gcloud $args ''
  if ($args[0] -eq 'run') { $env:FLEET_TEST_IMAGE } }
function kubectl { Write-Call kubectl $args ($input | Out-String)
  $a = @($args | Where-Object { $_ -notin '--context', $env:FLEET_TEST_CONTEXT })
  if ($a[0] -eq 'config' -and $a[1] -eq 'current-context') { $env:FLEET_TEST_CONTEXT }
  elseif ($a[0] -eq 'version') { '{"serverVersion":{"minor":"' + $env:FLEET_TEST_MINOR + '","gitVersion":"v1.' + $env:FLEET_TEST_MINOR + '.8-gke.1"}}' }
  elseif ($a[0] -eq 'kustomize') { Get-Content $env:FLEET_TEST_RENDERED -Raw }
  elseif ($a[0] -eq 'get' -and $a[1] -eq 'crd') { $env:FLEET_TEST_GATEWAY }
  elseif ($a[0] -eq 'get' -and $a[1] -eq 'svc') { 'ClusterIP'; $env:FLEET_TEST_SVC_TYPE
    if ($env:FLEET_TEST_LIST_FAILS -eq 'svc') { $global:LASTEXITCODE = 1 } }
  elseif ($a[0] -eq 'get' -and $a[1] -like 'pvc,pv,ingress*') { $env:FLEET_TEST_LEFTOVERS -split ';' | Where-Object { $_ }
    if ($env:FLEET_TEST_LIST_FAILS -eq 'disks') { $global:LASTEXITCODE = 1 } } }
function helm { Write-Call helm $args ''
  if ($args -contains 'list') { '[{"app_version":"2.21.1"}]' } }
function aws { Write-Call aws $args ''; '{"AccessKeyId":"AKIATEST","SecretAccessKey":"x","SessionToken":"y"}' }
function uv { Write-Call uv $args '' }
function Unlock-SecretStore { }
function Get-Secret { param($Vault, $Name, [switch]$AsPlainText)
  Write-Call Get-Secret @($Name) ''
  (Get-Content $env:FLEET_TEST_VAULT -Raw | ConvertFrom-Json).$Name }
"""


def rendered_fixture() -> str:
    """Stands in for `kubectl kustomize k8s/gke`: the manifests with their placeholders (CI has no kubectl)."""
    files = [
        ROOT / "k8s" / "worker" / f
        for f in ("namespace.yaml", "networkpolicy.yaml", "scaledjob.yaml")
    ]
    files.append(ROOT / "k8s" / "gke" / "cluster-trigger-auth.yaml")
    return "\n---\n".join(f.read_text(encoding="utf-8") for f in files)


def run(
    tmp_path,
    arguments="-Jobs 0 -WatchSeconds 0",
    *,
    minor="35",
    image=IMAGE,
    leftovers="",
    svc_type="",
    gateway="",
    list_fails="",
    context=CONTEXT,
    rendered=None,
):
    log = tmp_path / "calls.jsonl"
    log.unlink(missing_ok=True)
    (tmp_path / "vault.json").write_text(json.dumps(VAULT), encoding="utf-8")
    (tmp_path / "rendered.yaml").write_text(rendered or rendered_fixture(), encoding="utf-8")
    (tmp_path / "stand-ins.ps1").write_text(STAND_INS, encoding="utf-8")
    tf_gke = (
        tmp_path / "tf-gke.ps1"
    )  # the stack wrapper: records the destroy instead of running Terraform
    tf_gke.write_text(
        'Add-Content $env:FLEET_TEST_LOG (\'{"cmd":"tf-gke","args":\' + (ConvertTo-Json -Compress @($args)) + \',"stdin":""}\')\n'
        "$global:LASTEXITCODE = 0\n",
        encoding="utf-8",
    )
    command = (
        f". '{tmp_path / 'stand-ins.ps1'}'; try {{ & '{SCRIPT}' -BrokerUrl '{URL}' -TfGke '{tf_gke}' {arguments} }}"
        ' finally { "LEFT=[$env:FLEET_ADMIN_TOKEN$env:AWS_SESSION_TOKEN$env:FLEET_BROKER_URL]" }'
    )
    env = {
        **os.environ,
        "FLEET_TEST_LOG": str(log),
        "FLEET_TEST_VAULT": str(tmp_path / "vault.json"),
        "FLEET_TEST_RENDERED": str(tmp_path / "rendered.yaml"),
        "FLEET_TEST_CONTEXT": context,
        "FLEET_TEST_MINOR": minor,
        "FLEET_TEST_IMAGE": image,
        "FLEET_TEST_LEFTOVERS": leftovers,
        "FLEET_TEST_SVC_TYPE": svc_type,
        "FLEET_TEST_GATEWAY": gateway,
        "FLEET_TEST_LIST_FAILS": list_fails,
        "NO_COLOR": "1",
    }
    for k in ("FLEET_ADMIN_TOKEN", "AWS_SESSION_TOKEN", "AWS_ACCESS_KEY_ID", "FLEET_BROKER_URL"):
        env.pop(k, None)
    proc = subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    calls = (
        [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        if log.exists()
        else []
    )
    return proc, calls


def manifests(calls):
    """Each manifest kubectl applied from stdin: parsed JSON, or the rendered YAML text."""
    out = []
    for c in calls:
        if c["cmd"] == "kubectl" and "apply" in c["args"] and c["args"][-2:] == ["-f", "-"]:
            text = c["stdin"].strip()
            out.append(json.loads(text) if text.startswith("{") else text)
    return out


def secrets(calls):
    return {
        m["metadata"]["name"]: m
        for m in manifests(calls)
        if isinstance(m, dict) and m["kind"] == "Secret"
    }


def test_each_token_lives_where_its_only_reader_is_and_keda_is_held_to_its_namespace(tmp_path):
    proc, calls = run(tmp_path)
    assert proc.returncode == 0, proc.stderr
    s = secrets(calls)
    assert s["fleet-worker-token"]["metadata"]["namespace"] == "fleet"  # the pods
    assert (
        s["fleet-scaler-token"]["metadata"]["namespace"] == "keda"
    )  # KEDA, through a ClusterTriggerAuthentication
    assert (
        base64.b64decode(s["fleet-scaler-token"]["data"]["token"]).decode()
        == VAULT["FLEET_WORKER_TOKEN_GKE_SCALER"]
    )
    assert (
        base64.b64decode(s["fleet-worker-token"]["data"]["token"]).decode()
        == VAULT["FLEET_WORKER_TOKEN_GKE"]
    )
    install = next(c["args"] for c in calls if c["cmd"] == "helm" and "upgrade" in c["args"])
    assert install[install.index("--set") + 1] == "permissions.operator.restrict.secret=true"
    assert install[install.index("--namespace") + 1] == "keda"


def test_the_cluster_is_reached_through_its_dns_endpoint_and_named_on_every_call(tmp_path):
    _, calls = run(tmp_path)
    creds = next(
        c["args"] for c in calls if c["cmd"] == "gcloud" and "get-credentials" in c["args"]
    )
    assert "--dns-endpoint" in creds
    for c in calls:
        a = c["args"]
        if c["cmd"] == "kubectl" and a[:1] not in (["kustomize"], ["config"]):
            assert a[:2] == ["--context", CONTEXT], a
        if c["cmd"] == "helm" and a[:1] != ["repo"]:
            assert a[:2] == ["--kube-context", CONTEXT], a


def test_the_context_name_and_tokens_are_never_printed(tmp_path):
    proc, calls = run(tmp_path, "-Jobs 3 -WatchSeconds 0")
    assert proc.returncode == 0, proc.stderr
    assert PROJECT not in proc.stdout + proc.stderr  # the context name holds the project ID
    for c in calls:
        for secret in SECRETS:
            assert all(secret not in a for a in c["args"])
            assert secret not in c["stdin"]
    assert "LEFT=[]" in proc.stdout


def test_the_rendered_scaledjob_gets_the_digest_pinned_image(tmp_path):
    _, calls = run(tmp_path)
    (scaledjob,) = [m for m in manifests(calls) if isinstance(m, str)]
    assert f"image: {IMAGE}" in scaledjob
    assert f'url: "{URL}/queue?capability=' in scaledjob
    assert "${" not in scaledjob


@pytest.mark.parametrize(
    "image",
    [
        "us-central1-docker.pkg.dev/fake-project-123/fleet/worker:latest",  # a tag, not a digest
        "docker.io/library/worker@sha256:" + "ab" * 32,  # not our registry
        "",
    ],
)
def test_an_image_not_pinned_in_our_registry_installs_nothing(tmp_path, image):
    proc, calls = run(tmp_path, image=image)
    assert proc.returncode != 0 and "digest" in proc.stderr
    assert not any(c["cmd"] == "helm" for c in calls)
    assert manifests(calls) == []


@pytest.mark.parametrize("minor", ["33", "37"])
def test_a_kubernetes_keda_is_not_tested_on_installs_nothing(tmp_path, minor):
    proc, calls = run(tmp_path, minor=minor)
    assert proc.returncode != 0 and "1.34-1.36" in proc.stderr
    assert not any(c["cmd"] == "helm" for c in calls)


def test_the_cluster_is_destroyed_at_the_end_with_the_prompt_then_its_context_removed(tmp_path):
    proc, calls = run(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert [c["args"] for c in calls if c["cmd"] == "tf-gke"] == [
        ["destroy"]
    ]  # no -auto-approve: the yes prompt
    removed = [
        c["args"][1:3] for c in calls[-3:] if c["cmd"] == "kubectl" and c["args"][0] == "config"
    ]
    assert removed == [
        [f"delete-{w}", CONTEXT] for w in ("context", "cluster", "user")
    ]  # all hold the project ID
    assert "still be running" not in proc.stdout


def test_keep_cluster_keeps_it_and_says_it_bills(tmp_path):
    proc, calls = run(tmp_path, "-Jobs 0 -WatchSeconds 0 -KeepCluster")
    assert proc.returncode == 0, proc.stderr
    assert not any(c["cmd"] == "tf-gke" for c in calls)
    assert "bills" in proc.stdout


@pytest.mark.parametrize(
    "outliver",
    [
        {"svc_type": "LoadBalancer"},
        {"leftovers": "persistentvolumeclaim/data"},
        {"leftovers": "persistentvolume/pvc-123"},  # a Retain disk outlives its claim
        {"leftovers": "ingress.networking.k8s.io/web"},
    ],
)
def test_anything_that_would_outlive_the_cluster_blocks_the_destroy(tmp_path, outliver):
    proc, calls = run(tmp_path, **outliver)
    assert proc.returncode != 0 and "outlive" in proc.stderr
    assert not any(c["cmd"] == "tf-gke" for c in calls)
    assert "still be running and billing" in proc.stdout


def test_gateways_are_checked_where_the_gateway_api_exists(tmp_path):
    _, calls = run(
        tmp_path,
        gateway="customresourcedefinition.apiextensions.k8s.io/gateways.gateway.networking.k8s.io",
    )
    listed = [
        c["args"]
        for c in calls
        if c["cmd"] == "kubectl" and "-o" in c["args"] and "name" in c["args"]
    ]
    assert any("pvc,pv,ingress,gateways.gateway.networking.k8s.io" in a for a in listed)


@pytest.mark.parametrize("listing", ["disks", "svc"])
def test_a_failed_listing_never_counts_as_nothing_left(tmp_path, listing):
    proc, calls = run(tmp_path, list_fails=listing)  # e.g. the login expired during the watch
    assert proc.returncode != 0
    assert not any(c["cmd"] == "tf-gke" for c in calls)


def test_a_failure_before_the_destroy_says_the_cluster_still_bills(tmp_path):
    proc, _ = run(tmp_path, minor="37")
    assert proc.returncode != 0
    assert "fleet-gke may still be running and billing" in proc.stdout


def test_only_the_context_get_credentials_just_wrote_is_used(tmp_path):
    proc, calls = run(tmp_path, context="kind-fleet")  # a stale or different current context
    assert proc.returncode != 0 and "not fleet-gke" in proc.stderr
    assert not any(c["cmd"] == "helm" for c in calls)


def test_keda_is_pinned_to_one_chart_version_and_its_images_by_digest(tmp_path):
    _, calls = run(tmp_path)
    install = next(c["args"] for c in calls if c["cmd"] == "helm" and "upgrade" in c["args"])
    assert install[install.index("--version") + 1] == "2.21.1"
    sets = [install[i + 1] for i, a in enumerate(install) if a == "--set"]
    for image in ("keda", "metricsApiServer", "webhooks"):
        (pin,) = [s for s in sets if s.startswith(f"image.{image}.tag=")]
        assert re.fullmatch(rf"image\.{image}\.tag=2\.21\.1@sha256:[0-9a-f]{{64}}", pin)
