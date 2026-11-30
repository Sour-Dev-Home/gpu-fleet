output "cluster_name" {
  value = google_container_cluster.fleet.name
}

output "cluster_location" {
  value = google_container_cluster.fleet.location
}

output "get_credentials" {
  description = "Points kubectl at the cluster through its DNS endpoint (IAM-checked; there is no IP endpoint)."
  value       = "gcloud container clusters get-credentials ${google_container_cluster.fleet.name} --location ${google_container_cluster.fleet.location} --dns-endpoint"
}
