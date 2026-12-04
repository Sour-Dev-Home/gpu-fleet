# The off-site copy of the review work (ADR 0060): one private bucket for a restic repository holding the SMALL files
# only (about 10 MB today). restic encrypts on the PC, so the bucket only ever holds ciphertext.
#
# The unattended weekly job writes as the service account `fleet-backup-writer`, which holds one role on THIS bucket and
# nothing else. There is no key for it: the maintainer's login may impersonate it (`gcloud auth application-default login
# --impersonate-service-account=...`), so restic holds short-lived tokens. Be clear about what that buys: the ADC file
# still stores the maintainer's own Owner refresh token as `source_credentials`, so a stolen ADC file gives the whole
# project. Impersonation narrows what restic does, not what a thief gets (ADR 0060, open question).

resource "google_service_account" "writer" {
  account_id   = "fleet-backup-writer"
  display_name = "Review backup writer (ADR 0060)"
  description  = "restic on the maintainer's PC, through impersonation. Object access on the backup bucket only."
}

# restic's gs backend creates, reads, lists and DELETES objects (locks and, on forget --prune, old packs, indexes and
# snapshots), so objectCreator + objectViewer would break the weekly prune. roles/storage.objectUser is the smallest
# predefined role with create/get/list/update/delete on objects, and no storage.buckets.* and no IAM permissions: it can
# not change the bucket's IAM, versioning or lifecycle. It CAN delete noncurrent versions (storage.objects.delete covers
# a specific generation too), so versioning protects against mistakes, not against a stolen writer: the 7-day soft delete
# (below) is the net for that, and only the Owner can restore. See ADR 0060.
resource "google_storage_bucket_iam_member" "writer" {
  bucket = google_storage_bucket.backup.name
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.writer.email}"
}

# Additive on this one service account: the maintainer (from the vault) may mint short-lived tokens as the writer.
resource "google_service_account_iam_member" "maintainer_impersonates" {
  service_account_id = google_service_account.writer.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = var.maintainer_member
}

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
