# The fleet's AWS resources (ADR 0017). Phase 3: the results bucket. Phase 4: the broker's role (broker_role.tf).

resource "random_id" "suffix" {
  byte_length = 3
}

# Results are content-addressed: a key's bytes never change, so old versions would add nothing.
module "results" {
  source     = "../modules/private-bucket"
  name       = "fleet-results-${random_id.suffix.hex}"
  versioning = false

  # Q149 (ADR 0039): a footage clip is copyrighted material; its copy in S3 is only a hand-off to the maintainer's
  # own workers, so it expires after 14 days (broker/src/fleet_broker/s3.py input_key: inputs/<data class>/<sha256>).
  # Results are the cache and are kept; derived and open inputs are not expired.
  expire_prefix_days = { "inputs/footage/" = 14 }

  # Q94: only the broker's role and the maintainer's admin role touch objects (see the module). The probe script
  # and `aws s3` on this bucket must run as the admin role, or they get 403. Since ADR 0069 every write must also be
  # conditional (If-None-Match: *) and STANDARD class, for every principal; so a re-upload of an expiring footage
  # input first deletes the old object (the broker does, app.py input_upload_urls) to restart the 14-day clock.
  data_allowed_principal_arns = [aws_iam_role.broker.arn, var.admin_principal_arn]

  # ADR 0069: unversioned bucket, so refuse unconditional and non-STANDARD writes for everyone.
  require_conditional_standard_writes = true
}
