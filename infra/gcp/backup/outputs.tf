# The restic repository string for FLEET_BACKUP_GCS_REPO (it names the bucket, so it is printed, not committed).
output "restic_repository" {
  description = "gs:<bucket>:/review, the value of FLEET_BACKUP_GCS_REPO."
  value       = "gs:${google_storage_bucket.backup.name}:/review"
}

output "writer_service_account" {
  description = "The writer's email, for `gcloud auth application-default login --impersonate-service-account=<this>`."
  value       = google_service_account.writer.email
}
