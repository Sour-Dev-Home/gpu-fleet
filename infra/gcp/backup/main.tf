# The off-site copy of the review work (ADR 0060): one private bucket for a restic repository holding the SMALL files
# only (about 10 MB today). The PC writes to it with the maintainer's own login (application default credentials):
# no service account, no key. restic encrypts on the PC, so the bucket only ever holds ciphertext.
#
# The maintainer is the project's Owner, so no IAM binding is made here. Nothing grants anyone else access.

resource "google_storage_bucket" "backup" {
  name     = var.bucket_name
  location = var.region

  storage_class               = "STANDARD"
  uniform_bucket_level_access = true       # no per-object ACLs, IAM only
  public_access_prevention    = "enforced" # no allUsers / allAuthenticatedUsers binding can ever take effect

  # Overwrite and delete leave the old version for `noncurrent_days`: a bad prune or a mistaken command is recoverable.
  versioning {
    enabled = true
  }

  # Only superseded versions expire. A live object (the repository itself) never does: restic's own `forget --prune`
  # is the retention for snapshots.
  lifecycle_rule {
    condition {
      days_since_noncurrent_time = var.noncurrent_days
      with_state                 = "ARCHIVED"
    }
    action {
      type = "Delete"
    }
  }

  soft_delete_policy {
    retention_duration_seconds = 604800 # the default 7 days, written out so a provider default change cannot drop it
  }

  # Irreplaceable data: Terraform may not destroy or empty it. To retire the bucket, remove these two lines on purpose.
  force_destroy = false
  lifecycle {
    prevent_destroy = true
  }
}
