# A GKE Autopilot cluster for KEDA-scaled workers (ADR 0034, ADR 0035). Created for a session, destroyed after it:
# the cluster fee is covered by the free tier (one Autopilot cluster per billing account), but KEDA's own pods and
# the workers bill while it exists.

# Not disabled on destroy: turning an API off is slow and would fail the next session's create for minutes.
resource "google_project_service" "container" {
  service            = "container.googleapis.com"
  disable_on_destroy = false
}

# The nodes' own identity. Without one, Autopilot uses the Compute Engine default service account, which usually
# holds project Editor. Pods never see it (Autopilot's metadata server hides it), so this is defence in depth against
# a container escape. The role is only what a node needs: logs, metrics, pulling images.
resource "google_service_account" "nodes" {
  account_id   = "fleet-gke-nodes"
  display_name = "fleet GKE Autopilot nodes (ADR 0035)"
}

resource "google_project_iam_member" "nodes" {
  project = var.project_id
  role    = "roles/container.defaultNodeServiceAccount"
  member  = "serviceAccount:${google_service_account.nodes.email}"
}

# The node role holds no Artifact Registry permission: without this the worker pods sit in ImagePullBackOff. Read
# access to the one repository the broker stack owns (infra/gcp/fleet, "fleet"), never to the project's others.
resource "google_artifact_registry_repository_iam_member" "nodes_pull" {
  location   = var.region
  repository = "fleet"
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${google_service_account.nodes.email}"
}

# Accepted finding (ADR 0035, Q121): "no master authorized networks". There is no IP endpoint to put an allowlist
# on (ip_endpoints_config.enabled = false); the only way in is the DNS endpoint, where IAM checks every request.
#trivy:ignore:GCP-0061
resource "google_container_cluster" "fleet" {
  name     = var.cluster_name
  location = var.region # regional: Autopilot clusters always are

  enable_autopilot = true # Google runs the nodes; pods are billed by what they request

  # Destroyed after every session, so Terraform must be allowed to: provider 5+ defaults this to true.
  deletion_protection = false

  # Q120: Stable (Kubernetes 1.35 today), inside the range KEDA 2.21 is tested on (1.34-1.36). Regular gives 1.37.
  release_channel {
    channel = "STABLE"
  }

  # Q121: the control plane only through its DNS endpoint, where every request is checked against IAM. No IP
  # endpoint at all: nothing to allowlist, and nothing for the internet to reach but Google's front end.
  control_plane_endpoints_config {
    dns_endpoint_config {
      allow_external_traffic = true
      # Kubernetes tokens and client certificates are not accepted there either: IAM only. Both are the defaults,
      # stated so that a provider default changing cannot widen access unseen.
      enable_k8s_tokens_via_dns = false
      enable_k8s_certs_via_dns  = false
    }
    ip_endpoints_config {
      enabled = false
    }
  }

  cluster_autoscaling {
    auto_provisioning_defaults {
      service_account = google_service_account.nodes.email
      oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"] # IAM decides; the scope does not narrow it
    }
  }

  resource_labels = {
    purpose = "fleet-workers"
  }

  # The roles are granted before the cluster creates nodes that use them.
  depends_on = [
    google_project_service.container,
    google_project_iam_member.nodes,
    google_artifact_registry_repository_iam_member.nodes_pull,
  ]
}
