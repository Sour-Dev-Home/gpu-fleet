"""k8s/ (phase 7, ADR 0034): the rules the manifests must keep, checked as text (the tests are stdlib only).

kubectl validates the schema when the run script applies them; these tests guard the decisions behind them.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
K8S = ROOT / "k8s"
SCALEDJOB = (K8S / "worker" / "scaledjob.yaml").read_text(encoding="utf-8")
TRIGGER_AUTH = (K8S / "worker" / "trigger-auth.yaml").read_text(encoding="utf-8")
KIND = (K8S / "kind" / "cluster.yaml").read_text(encoding="utf-8")
WORKER_CLI = (ROOT / "worker" / "src" / "fleet_worker" / "cli.py").read_text(encoding="utf-8")


def value(text: str, key: str) -> str:
    """The value of the one `key:` line in a manifest, unquoted and without its comment."""
    found = re.findall(rf"^\s*{re.escape(key)}:\s*(.+?)\s*(?:#.*)?$", text, flags=re.MULTILINE)
    assert len(found) == 1, f"{key}: expected one line, found {found}"
    return found[0].strip("\"'")


def all_yaml() -> dict[Path, str]:
    return {p: p.read_text(encoding="utf-8") for p in K8S.rglob("*.yaml")}


def test_kind_is_pinned_to_a_kubernetes_keda_supports_by_digest():
    image = value(KIND, "image")
    assert re.fullmatch(r"kindest/node:v1\.36\.\d+@sha256:[0-9a-f]{64}", image), image


def test_at_most_three_workers_and_no_kubernetes_retries():
    assert value(SCALEDJOB, "maxReplicaCount") == "3"
    assert value(SCALEDJOB, "backoffLimit") == "0"  # the broker's lease and attempts own retries
    assert value(SCALEDJOB, "restartPolicy") == "Never"


def test_a_hung_worker_is_bounded_and_stops_claiming_first():
    deadline = int(value(SCALEDJOB, "activeDeadlineSeconds"))
    m = re.search(r"name: FLEET_STOP_CLAIMING_AFTER\s+value: (\d+)m", SCALEDJOB)
    assert m, "FLEET_STOP_CLAIMING_AFTER must be set in minutes"
    assert 0 < int(m.group(1)) * 60 < deadline <= 3600


def test_the_queue_query_names_what_the_worker_runs():
    # A mismatch starts pods for jobs they cannot lease: they idle, then exit, every 30 s.
    url = value(SCALEDJOB, "url")
    runner = re.search(r"name: FLEET_RUNNER\s+value: (\w+)", SCALEDJOB).group(1)
    versions = re.search(
        rf"^{runner}\.prompt_versions = frozenset\(\{{(.+?)\}}\)", WORKER_CLI, re.MULTILINE
    )
    models = re.search(rf"^{runner}\.models = frozenset\(\{{(.+?)\}}\)", WORKER_CLI, re.MULTILINE)
    assert versions and models, f"no prompt versions or models for runner {runner!r} in cli.py"
    query = dict(p.split("=", 1) for p in url.split("?", 1)[1].split("&"))
    assert f'"{query["capability"]}"' in versions.group(1).split(", ")
    assert f'"{query["model"]}"' in models.group(1).split(", ")


def test_the_scaler_uses_the_queue_with_a_bearer_token_from_its_own_secret():
    assert re.findall(r"^\s*- type: (\S+)$", SCALEDJOB, re.MULTILINE) == ["metrics-api"]
    assert value(SCALEDJOB, "authMode") == "bearer"
    assert value(SCALEDJOB, "valueLocation") == "claimable"
    auth_name = re.search(r"^metadata:\s+name: (\S+)$", TRIGGER_AUTH, re.MULTILINE).group(1)
    assert re.search(rf"authenticationRef:\s+name: {auth_name}\b", SCALEDJOB)
    assert re.search(r"- parameter: token\s+name: fleet-scaler-token\s+key: token", TRIGGER_AUTH)


def test_only_keda_holds_the_scaler_token_and_only_pods_the_worker_token():
    assert "fleet-scaler-token" not in SCALEDJOB  # the pods never mount it
    assert "fleet-worker-token" not in TRIGGER_AUTH
    assert re.search(
        r"name: FLEET_WORKER_TOKEN\s+valueFrom:\s+secretKeyRef:\s+name: fleet-worker-token",
        SCALEDJOB,
    )


def test_scaling_fits_a_count_without_leased_jobs_and_keeps_running_jobs():
    assert value(SCALEDJOB, "pollingInterval") == "30"
    assert value(SCALEDJOB, "targetValue") == "5"
    assert value(SCALEDJOB, "activationTargetValue") == "0"
    # claimable leaves out leased jobs, so the default strategy's "minus running" would count them twice
    assert re.search(r"^  scalingStrategy:\s+strategy: accurate$", SCALEDJOB, re.MULTILINE)
    # the default rollout deletes running Jobs when the ScaledJob changes: workers killed mid-job
    assert re.search(r"^  rollout:\s+strategy: gradual$", SCALEDJOB, re.MULTILINE)


def test_the_pods_are_locked_down():
    for line in (
        "automountServiceAccountToken: false",
        "runAsNonRoot: true",
        "runAsUser: 10001",
        "runAsGroup: 10001",
        "allowPrivilegeEscalation: false",
        "readOnlyRootFilesystem: true",
        "capabilities: { drop: [ALL] }",
        "seccompProfile: { type: RuntimeDefault }",
    ):
        # a live line, not a commented-out one
        assert re.search(rf"^\s*{re.escape(line)}(\s+#.*)?$", SCALEDJOB, re.MULTILINE), line
    dockerfile = (ROOT / "worker" / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(
        r"^USER 10001\b", dockerfile, re.MULTILINE
    )  # the UID the manifest states is the image's
    namespace = (K8S / "worker" / "namespace.yaml").read_text(encoding="utf-8")
    assert "pod-security.kubernetes.io/enforce: restricted" in namespace


def test_no_live_endpoint_or_secret_is_committed():
    for path, text in all_yaml().items():
        assert not re.search(r"https?://", text), (
            f"{path.name}: a URL belongs in the run script, not here"
        )
        assert not re.search(r"^\s*(data|stringData):", text, re.MULTILINE), (
            f"{path.name}: Secrets are made from the vault"
        )
        assert "kind: Secret" not in text, path.name
    assert "${FLEET_BROKER_URL}" in SCALEDJOB and "${FLEET_WORKER_IMAGE}" in SCALEDJOB


def test_every_resource_is_in_the_kustomization():
    kustomization = (K8S / "worker" / "kustomization.yaml").read_text(encoding="utf-8")
    listed = set(re.findall(r"^\s+- (\S+\.yaml)$", kustomization, re.MULTILINE))
    on_disk = {p.name for p in (K8S / "worker").glob("*.yaml")} - {"kustomization.yaml"}
    assert listed == on_disk


def test_workers_reach_only_dns_and_https():
    policy = (K8S / "worker" / "networkpolicy.yaml").read_text(encoding="utf-8")
    assert re.search(r"podSelector:\s+matchLabels:\s+app: fleet-worker", policy)
    assert re.search(r"app: fleet-worker", SCALEDJOB)  # the label the policy selects is on the pods
    assert "policyTypes: [Ingress, Egress]" in policy and "ingress: []" in policy
    ports = re.findall(r"protocol: (\w+), port: (\d+)", policy)
    assert sorted(set(ports)) == [("TCP", "443"), ("TCP", "53"), ("UDP", "53")]


GKE = (K8S / "gke" / "kustomization.yaml").read_text(encoding="utf-8")
GKE_AUTH = (K8S / "gke" / "cluster-trigger-auth.yaml").read_text(encoding="utf-8")


def test_on_gke_keda_reads_the_scaler_token_from_its_own_namespace_only():
    # the namespaced TriggerAuthentication (its Secret beside the workers' token) is deleted, not left beside
    assert re.search(
        r"\$patch: delete\s+apiVersion: keda\.sh/v1alpha1\s+kind: TriggerAuthentication\b", GKE
    )
    # the ScaledJob points at the cluster-scoped one, whose Secret lives in the keda namespace
    assert re.search(
        r"op: replace\s+path: /spec/triggers/0/authenticationRef\s+value:\s+name: fleet-scaler\s+"
        r"kind: ClusterTriggerAuthentication\b",
        GKE,
    )
    assert value(GKE_AUTH, "kind") == "ClusterTriggerAuthentication"
    assert re.search(r"^metadata:\s+name: fleet-scaler$", GKE_AUTH, re.MULTILINE)
    assert re.search(r"- parameter: token\s+name: fleet-scaler-token\s+key: token", GKE_AUTH)


def test_on_gke_the_workers_run_on_spot_and_stop_inside_its_reclaim_notice():
    assert re.search(
        r"path: /spec/jobTargetRef/template/spec/nodeSelector\s+value:\s+cloud\.google\.com/gke-spot: \"true\"",
        GKE,
    )
    grace = re.search(
        r"path: /spec/jobTargetRef/template/spec/terminationGracePeriodSeconds\s+value: (\d+)", GKE
    )
    assert grace and int(grace.group(1)) <= 25  # of the 30 s Spot notice, the pods get at most 25 s
    assert re.search(
        r"^resources:\s+- \.\./worker\s+- cluster-trigger-auth\.yaml", GKE, re.MULTILINE
    )
