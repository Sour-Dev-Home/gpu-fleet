"""scripts/kind-up.ps1 (ADR 0034): run for real under PowerShell, with every external command replaced by a stand-in
that records its arguments and stdin. The rules: tokens reach kubectl only through stdin; KEDA, the namespace, the
Secrets and the ConfigMap go in before the ScaledJob; nothing is applied with a placeholder left; a cluster on the
wrong Kubernetes version is refused unless -Recreate; every call names the kind-fleet context; jobs are enqueued
only when asked for, and the credentials for it never outlive the script."""

import base64
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "kind-up.ps1"
PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(PWSH is None, reason="PowerShell 7 is not installed")

VAULT = {
    # Fakes, low-entropy on purpose: unique enough to search for, plain enough for the secret scanner.
    "FLEET_WORKER_TOKEN_KIND": "fake-worker-" + "w" * 24,
    "FLEET_WORKER_TOKEN_KIND_SCALER": "fake-scaler-" + "s" * 24,
    "FLEET_CLOUD_ADMIN_TOKEN": "fake-admin-" + "a" * 24,
    "FLEET_RESULTS_HOST": "results-test.s3.amazonaws.com",
}
AWS_SESSION = "fake-session-" + "z" * 16
SECRETS = [v for k, v in VAULT.items() if "TOKEN" in k] + [AWS_SESSION]
URL = "https://broker.example"
CONTEXT = ["--context", "kind-fleet"]

STAND_INS = r"""
function Write-Call([string]$cmd, $argv, $stdin) {
  $line = [ordered]@{ cmd = $cmd; args = @($argv | ForEach-Object { "$_" }); stdin = "$stdin" } | ConvertTo-Json -Compress
  Add-Content -Path $env:FLEET_TEST_LOG -Value $line
  $global:LASTEXITCODE = 0
}
function kind { Write-Call kind $args ($input | Out-String)
  if ($args[0] -eq 'get') { $env:FLEET_TEST_CLUSTERS -split ',' | Where-Object { $_ } } }
function kubectl { Write-Call kubectl $args ($input | Out-String)
  $a = @($args | Where-Object { $_ -notin '--context', 'kind-fleet' })
  if ($a[0] -eq 'get' -and $a[1] -eq 'nodes') { $env:FLEET_TEST_NODE }
  elseif ($a[0] -eq 'kustomize') { Get-Content $env:FLEET_TEST_RENDERED -Raw } }
function helm { Write-Call helm $args ($input | Out-String)
  if ($args -contains 'list') { '[{"app_version":"2.21.1"}]' } }
function docker { Write-Call docker $args '' }
function aws { Write-Call aws $args ''
  '{"Version":1,"AccessKeyId":"AKIATEST","SecretAccessKey":"aws-secret-key-test","SessionToken":"' + $env:FLEET_TEST_AWS_SESSION + '"}' }
function uv { Write-Call uv $args ''
  if ($env:FLEET_ADMIN_TOKEN -and $env:AWS_SESSION_TOKEN) { Add-Content $env:FLEET_TEST_LOG '{"cmd":"uv-env","args":[],"stdin":"set"}' }
  if ($env:AWS_CREDENTIAL_EXPIRATION) { Add-Content $env:FLEET_TEST_LOG '{"cmd":"uv-stale-expiry","args":[],"stdin":""}' }
  if ($env:FLEET_TEST_UV_FAILS) { $global:LASTEXITCODE = 1 } }
function git { Write-Call git $args ''
  if ($args[0] -eq 'status') { $env:FLEET_TEST_DIRTY } else { 'abc1234' } }
function Unlock-SecretStore { }
function Get-Secret { param($Vault, $Name, [switch]$AsPlainText)
  Write-Call Get-Secret @($Name) ''
  (Get-Content $env:FLEET_TEST_VAULT -Raw | ConvertFrom-Json).$Name }
"""


def rendered_fixture() -> str:
    """What `kubectl kustomize k8s/worker` prints: the real manifests, placeholders and all."""
    names = ("namespace.yaml", "trigger-auth.yaml", "networkpolicy.yaml", "scaledjob.yaml")
    return "\n---\n".join((ROOT / "k8s" / "worker" / f).read_text(encoding="utf-8") for f in names)


def run(
    tmp_path,
    arguments="-Jobs 0 -WatchSeconds 0",
    *,
    node="v1.36.4",
    clusters="fleet",
    rendered=None,
    url=URL,
    vault=None,
    dirty="",
    uv_fails=False,
    stale_expiry=False,
):
    log = tmp_path / "calls.jsonl"
    log.unlink(missing_ok=True)
    vault_file = tmp_path / "vault.json"
    vault_file.write_text(json.dumps(vault or VAULT), encoding="utf-8")
    fixture = tmp_path / "rendered.yaml"
    fixture.write_text(rendered if rendered is not None else rendered_fixture(), encoding="utf-8")
    stand_ins = tmp_path / "stand-ins.ps1"
    stand_ins.write_text(STAND_INS, encoding="utf-8")
    # LEFT: what the script leaves in the caller's environment, printed even when it fails.
    quoted = url.replace("'", "''")
    command = (
        f". '{stand_ins}'; try {{ & '{SCRIPT}' -BrokerUrl '{quoted}' {arguments} }} finally "
        '{ "LEFT=[$env:FLEET_ADMIN_TOKEN$env:AWS_SESSION_TOKEN$env:AWS_ACCESS_KEY_ID$env:FLEET_BROKER_URL'
        '$env:AWS_CREDENTIAL_EXPIRATION]" }'
    )
    env = {
        **os.environ,
        "FLEET_TEST_LOG": str(log),
        "FLEET_TEST_VAULT": str(vault_file),
        "FLEET_TEST_NODE": node,
        "FLEET_TEST_CLUSTERS": clusters,
        "FLEET_TEST_RENDERED": str(fixture),
        "FLEET_TEST_DIRTY": dirty,
        "FLEET_TEST_AWS_SESSION": AWS_SESSION,
        "NO_COLOR": "1",
    }
    for k in (
        "FLEET_ADMIN_TOKEN",
        "AWS_SESSION_TOKEN",
        "AWS_ACCESS_KEY_ID",
        "FLEET_BROKER_URL",
        "AWS_CREDENTIAL_EXPIRATION",
    ):
        env.pop(k, None)
    if (
        stale_expiry
    ):  # what an earlier `--format powershell | Invoke-Expression` leaves in the shell
        env["AWS_CREDENTIAL_EXPIRATION"] = "2026-01-01T00:00:00Z"
    if uv_fails:
        env["FLEET_TEST_UV_FAILS"] = "1"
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


def plain(args):
    return [a for a in args if a not in CONTEXT]


def applies(calls):
    """(index in calls, what went in) per `kubectl apply`: a file name, a parsed JSON manifest, or rendered YAML."""
    out = []
    for i, c in enumerate(calls):
        a = plain(c["args"])
        if c["cmd"] == "kubectl" and a[:1] == ["apply"]:
            if a[-2:] == ["-f", "-"]:
                text = c["stdin"].strip()
                out.append((i, json.loads(text) if text.startswith("{") else text))
            else:
                out.append((i, a[-1]))
    return out


def kinds(calls):
    return [
        (m["kind"], m["metadata"]["name"]) if isinstance(m, dict) else m for _, m in applies(calls)
    ]


def test_sets_up_in_order_and_fills_the_placeholders(tmp_path):
    proc, calls = run(tmp_path)
    assert proc.returncode == 0, proc.stderr
    steps = kinds(calls)
    assert steps[:4] == [
        "k8s/worker/namespace.yaml",
        ("Secret", "fleet-worker-token"),
        ("Secret", "fleet-scaler-token"),
        ("ConfigMap", "fleet-worker"),
    ]
    assert len(steps) == 5
    scaledjob = steps[4]
    assert "kind: ScaledJob" in scaledjob
    assert f'url: "{URL}/queue?capability=' in scaledjob
    assert re.search(r"image: fleet-worker:k-abc1234\r?$", scaledjob, re.MULTILINE)
    assert "${" not in scaledjob
    config = applies(calls)[3][1]
    assert config["data"] == {
        "FLEET_BROKER_URL": URL,
        "FLEET_RESULTS_HOST": VAULT["FLEET_RESULTS_HOST"],
    }
    keda = next(i for i, c in enumerate(calls) if c["cmd"] == "helm" and "upgrade" in c["args"])
    assert keda < applies(calls)[0][0]  # the ScaledJob kind exists before anything uses it


def test_every_cluster_call_names_the_kind_context(tmp_path):
    _, calls = run(tmp_path)
    for c in calls:
        a = c["args"]
        if c["cmd"] == "kubectl" and a[:1] != ["kustomize"]:  # kustomize only renders files
            assert a[:2] == CONTEXT, a
        if c["cmd"] == "helm" and a[:1] != ["repo"]:
            assert a[:2] == ["--kube-context", "kind-fleet"], a


def test_tokens_reach_kubectl_only_through_stdin(tmp_path):
    proc, calls = run(tmp_path, "-Jobs 3 -WatchSeconds 0")
    assert proc.returncode == 0, proc.stderr
    for c in calls:
        for secret in SECRETS:
            assert all(secret not in a for a in c["args"]), f"{c['cmd']} got a token as an argument"
            assert secret not in c["stdin"]  # in a Secret it is base64, never plain
    for secret in SECRETS:
        assert secret not in proc.stdout + proc.stderr
    secrets = {
        m["metadata"]["name"]: m
        for _, m in applies(calls)
        if isinstance(m, dict) and m["kind"] == "Secret"
    }
    for name, vault_name in (
        ("fleet-worker-token", "FLEET_WORKER_TOKEN_KIND"),
        ("fleet-scaler-token", "FLEET_WORKER_TOKEN_KIND_SCALER"),
    ):
        assert base64.b64decode(secrets[name]["data"]["token"]).decode() == VAULT[vault_name]
    server_side = [c for c in calls if c["cmd"] == "kubectl" and "--server-side" in c["args"]]
    assert len(server_side) == 2  # the two Secrets: no copy in last-applied-configuration


@pytest.mark.parametrize("uv_fails", [False, True])
def test_the_enqueue_credentials_never_outlive_the_script(tmp_path, uv_fails):
    proc, calls = run(tmp_path, "-Jobs 3 -WatchSeconds 0", uv_fails=uv_fails)
    assert (proc.returncode != 0) == uv_fails
    assert any(c["cmd"] == "uv-env" for c in calls)  # they were there for the enqueue
    assert "LEFT=[]" in proc.stdout  # and gone afterwards, even when it failed


def test_a_leftover_placeholder_applies_nothing_of_the_workers(tmp_path):
    proc, calls = run(tmp_path, rendered=rendered_fixture() + "\n# ${FLEET_SOMETHING_NEW}\n")
    assert proc.returncode != 0
    assert "placeholder" in proc.stderr
    assert not any(isinstance(m, str) and "kind: ScaledJob" in m for _, m in applies(calls))


def test_a_cluster_on_another_kubernetes_is_refused_and_untouched(tmp_path):
    proc, calls = run(tmp_path, node="v1.37.0")
    assert proc.returncode != 0 and "-Recreate" in proc.stderr
    assert not any(c["cmd"] == "kind" and c["args"][:1] == ["delete"] for c in calls)
    assert not any(c["cmd"] in ("docker", "helm") for c in calls)  # nothing built or installed
    assert applies(calls) == []


def test_recreate_deletes_then_creates_from_the_pinned_config(tmp_path):
    proc, calls = run(tmp_path, "-Recreate -Jobs 0 -WatchSeconds 0")
    assert proc.returncode == 0, proc.stderr
    steps = [c["args"][:2] for c in calls if c["cmd"] == "kind"]
    assert steps.index(["delete", "cluster"]) < steps.index(["create", "cluster"])
    create = next(c for c in calls if c["cmd"] == "kind" and c["args"][:1] == ["create"])
    assert create["args"][-2:] == ["--config", "k8s/kind/cluster.yaml"]


def test_no_cluster_yet_creates_one_without_deleting(tmp_path):
    proc, calls = run(tmp_path, clusters="")
    assert proc.returncode == 0, proc.stderr
    assert [
        c["args"][0] for c in calls if c["cmd"] == "kind" and c["args"][0] in ("create", "delete")
    ] == ["create"]


def test_uncommitted_worker_changes_are_marked_in_the_image_tag(tmp_path):
    _, calls = run(tmp_path, dirty=" M worker/src/fleet_worker/cli.py")
    build = next(c["args"] for c in calls if c["cmd"] == "docker")
    assert build[build.index("-t") + 1] == "fleet-worker:k-abc1234-dirty"


def test_jobs_are_enqueued_only_when_asked_and_only_open(tmp_path):
    _, calls = run(tmp_path, "-Jobs 0 -WatchSeconds 0")
    assert not any(c["cmd"] in ("uv", "aws") for c in calls)
    assert ["FLEET_CLOUD_ADMIN_TOKEN"] not in [c["args"] for c in calls if c["cmd"] == "Get-Secret"]
    _, calls = run(tmp_path, "-Jobs 7 -Run kind-test -WatchSeconds 0")
    (enqueue,) = [c["args"] for c in calls if c["cmd"] == "uv"]
    assert enqueue[enqueue.index("--demo") + 1] == "7"
    assert enqueue[enqueue.index("--run") + 1] == "kind-test"
    assert enqueue[enqueue.index("--data-class") + 1] == "open"  # kind is cleared for open only


def test_keda_is_pinned_to_the_minor_the_adr_names(tmp_path):
    _, calls = run(tmp_path)
    install = next(c["args"] for c in calls if c["cmd"] == "helm" and "upgrade" in c["args"])
    assert install[install.index("--version") + 1] == "~2.21.0"
    assert "KEDA 2.21" in (
        ROOT / "docs" / "adr" / "0034-kubernetes-workers-scaled-by-keda.md"
    ).read_text("utf-8")


@pytest.mark.parametrize(
    "url",
    [
        "http://broker.example",
        "https://broker.example/x",
        "broker.example",
        'https://a"b.example',
        "https://user:pass@broker.example",
        "https://broker.example\n",
    ],
)
def test_a_bad_broker_url_is_refused_before_anything_is_built(tmp_path, url):
    proc, calls = run(tmp_path, url=url)
    assert proc.returncode != 0
    assert not any(c["cmd"] in ("docker", "helm") for c in calls)
    assert applies(calls) == []


def test_a_results_host_that_is_not_a_host_is_refused(tmp_path):
    proc, calls = run(
        tmp_path, vault={**VAULT, "FLEET_RESULTS_HOST": "bucket.s3.amazonaws.com\nextra: key"}
    )
    assert proc.returncode != 0 and "FLEET_RESULTS_HOST" in proc.stderr
    assert applies(calls) == []


def test_a_stale_credential_expiry_in_the_shell_is_cleared_for_the_enqueue(tmp_path):
    # botocore reads AWS_CREDENTIAL_EXPIRATION with the env credentials: a past one makes it raise
    # "refreshed credentials are still expired" (RuntimeError) on the first S3 call.
    proc, calls = run(tmp_path, "-Jobs 3 -WatchSeconds 0", stale_expiry=True)
    assert proc.returncode == 0, proc.stderr
    assert any(c["cmd"] == "uv-env" for c in calls)
    assert not any(c["cmd"] == "uv-stale-expiry" for c in calls)
    assert "LEFT=[]" in proc.stdout
