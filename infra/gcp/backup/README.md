# infra/gcp/backup

The private bucket for the off-site copy of the review work ([ADR 0060](../../../docs/adr/0060-review-backups-restic-tank-gcs.md)).
It is its own stack and state (`gcp/backup`), apart from `infra/gcp/fleet`, so a teardown of the fleet can never
take the backups with it. One bucket: uniform bucket-level access, public access prevention enforced, versioning (older
versions expire after 30 days), soft delete 7 days, `prevent_destroy`.

```powershell
gcloud auth application-default login                 # your own login; no service-account key exists
aws login --profile fleet                              # the state is in the AWS state bucket
./scripts/with-secrets.ps1 -Names TF_VAR_project_id,TF_VAR_backup_bucket_name -- terraform -chdir=infra/gcp/backup init
./scripts/with-secrets.ps1 -Names TF_VAR_project_id,TF_VAR_backup_bucket_name -- terraform -chdir=infra/gcp/backup plan -out tfplan
```
Review the plan (`infra-reviewer` and the maintainer) before `apply tfplan`. `terraform output -raw restic_repository`
is the value of `FLEET_BACKUP_GCS_REPO`. restic encrypts on the PC: the bucket holds ciphertext only. Cost: about 10 MB
and a few hundred object operations a week, well under a cent a month.
