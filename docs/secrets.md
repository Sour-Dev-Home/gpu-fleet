# Local secrets: how this project handles them

Rule of thumb, in order of preference:
1. **No secret at all**: log in instead. AWS through IAM Identity Center (`aws sso login`, short-lived credentials the
   CLI caches), Google Cloud (`gcloud auth login`, `gcloud auth application-default login`), GitHub (`gh auth login`,
   stored in Windows Credential Manager). In the cloud: roles, service accounts and workload identity federation.
2. **A secret that must exist on this PC** (a Kaggle API key, a Hugging Face token, the broker's admin token, a test
   worker token): the encrypted local vault `fleet` (PowerShell SecretManagement + SecretStore).
3. **A secret that must be shared with a deployment or live next to config** (Kubernetes secrets, a compose env
   file): encrypt it with **sops + age** and commit only the encrypted file `secrets/*.enc.yaml`.
4. **Never**: plain `.env` files in the repo, secrets in `*.tfvars`, in Dockerfiles or images, in notebook cells,
   in shell history, or pasted into a chat. Pre-commit (gitleaks), CI and GitHub push protection back this up.

## The master copy: a password manager (do this first)
Bitwarden (free, open source, audited) holds anything you'd hate to lose; the local vault below is only the working
copy for scripts. Setup:
1. Account with a master passphrase of 4-6 random words, written once on paper and kept safe at home.
2. Two-factor with an authenticator app (or a hardware key); **print the recovery code** and keep it with the
   passphrase.
3. Back up the age key: copy `%APPDATA%\sops\age\keys.txt` (three lines) into a Secure Note "age key: fleet repo"
   (free plan has no attachments; the key is short text). No email, no extra copies.
4. Over time: GitHub, Google and AWS recovery codes, the AWS root login (two-factor on root), API tokens you create.
If your PC dies, everything is rebuilt from Bitwarden. Offline alternative: KeePassXC with its database file in a
Syncthing-backed folder plus a USB copy (you own the backups).

## The vault (step 2)
- Add: `Set-Secret -Vault fleet -Name HF_TOKEN` (it prompts; the value never touches history).
- List: `Get-SecretInfo -Vault fleet`. Read for a check: `Get-Secret -Vault fleet HF_TOKEN -AsPlainText`.
- Use: `./scripts/with-secrets.ps1 -Names HF_TOKEN -- <command>` sets env vars for that one process only.
- Terraform: name the secret `TF_VAR_<variable>` and run `with-secrets.ps1 -Names TF_VAR_x -- terraform plan`;
  mark the variable `sensitive = true`. State can still hold secret values: keep state in the private, encrypted
  remote backend (phase 3), never in git. The live stacks have wrappers that pass the right names for you:
  `scripts/tf-fleet.ps1` (Google Cloud, ADR 0032) and `scripts/tf-aws.ps1` (AWS: `TF_VAR_alert_email`,
  `TF_VAR_admin_principal_arn`, `TF_VAR_broker_google_sa_unique_id`; ADR 0064).
- Alert email (ADR 0061): `TF_VAR_alert_email` (Terraform, already used by the 4xx alert) and `FLEET_ALERT_EMAIL` (local
  Grafana, same value). The Grafana Cloud contact point is typed into the console, not stored.
- Grafana Cloud (ADR 0027): `FLEET_GRAFANA_OTLP_URL`, `FLEET_GRAFANA_INSTANCE_ID` and one write-only token per source
  (`FLEET_GRAFANA_TOKEN_BROKER`, `_PC_ALLOY`, `_PC_WORKER`, 90-day expiry), plus `TF_VAR_grafana_otlp_endpoint` and
  `TF_VAR_grafana_instance_id`. Use and rotation: `infra/gcp/fleet/README.md` and `observability/alloy/README.md`.
- The vault locks after 15 minutes; `Unlock-SecretStore` to unlock early. Exam tie-in: same idea as Secrets Manager /
  Parameter Store, but local and free.
- Broker tokens (ADR 0011): two random, different tokens, generated straight into the vault so you never see them:
  ```powershell
  foreach ($n in 'FLEET_WORKER_TOKEN','FLEET_ADMIN_TOKEN') {
    Set-Secret -Vault fleet -Name $n -Secret ([Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)))
  }
  ./scripts/with-secrets.ps1 -Names FLEET_WORKER_TOKEN,FLEET_ADMIN_TOKEN -- uv run --directory broker --with uvicorn uvicorn fleet_broker.app:app
  ```
  Workers get only the worker token.
- Database password (ADR 0020): `FLEET_DB_PASSWORD`, for the Compose `postgres` service and the broker's
  `FLEET_DATABASE_URL`. Generate it into the vault as hex, not base64: it goes into a URL, where `+`, `/` and `=` break:
  ```powershell
  Set-Secret -Vault fleet -Name FLEET_DB_PASSWORD -Secret ([Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)))
  ./scripts/with-secrets.ps1 -Names FLEET_WORKER_TOKEN,FLEET_ADMIN_TOKEN,FLEET_DB_PASSWORD -- docker compose up --build
  ```
  Changing it later does not change a database that already exists: the password is set when the `postgres-data`
  volume is first initialised. Rotate with `ALTER ROLE fleet PASSWORD '...'` and then the vault, or `down -v` to start
  empty. Run the broker outside Compose with `FLEET_DATABASE_URL` in the vault (a `postgresql://` URL with the password).

- Review backups (ADR 0060): `RESTIC_PASSWORD`, the password of both restic repositories (the homelab pool and the
  GCS bucket). Generate it into the vault as in the runbook ("Review backups", step 8); `scripts/backup-review.ps1`
  reads it into the restic process's environment, never a command line. **It must also be on the paper copy next to the
  vault password**: the vault lives on the PC being backed up, so without the paper copy a dead PC means unreadable
  backups. Non-secret settings (`FLEET_BACKUP_TANK_REPO`, `FLEET_BACKUP_GCS_REPO`, `FLEET_BACKUP_SSH_KEY`) are user
  environment variables; the Terraform inputs `TF_VAR_backup_ipv4`, `TF_VAR_backup_allowed_source` and
  `TF_VAR_backup_bucket_name` are vault entries too, because they name hosts and buckets. The GCS side uses your own
  `gcloud auth application-default login`: no service-account key exists or is needed. The PC's backup SSH key
  (`fleet_backup_ed25519`, no passphrase, SFTP-chroot only) lives in your SSH folder and is never committed.

### Rotating broker tokens (no downtime)
The broker accepts a second, previous token per role while a rotation is under way, so workers switch one at a
time. The same steps work for `FLEET_ADMIN_TOKEN` (with `FLEET_ADMIN_TOKEN_PREVIOUS`).
1. Move the current value aside, then generate the new one straight into the vault:
   ```powershell
   Set-Secret -Vault fleet -Name FLEET_WORKER_TOKEN_PREVIOUS -Secret (Get-Secret -Vault fleet FLEET_WORKER_TOKEN)
   Set-Secret -Vault fleet -Name FLEET_WORKER_TOKEN -Secret ([Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)))
   ```
2. Restart the broker with both: `-Names FLEET_WORKER_TOKEN,FLEET_WORKER_TOKEN_PREVIOUS,FLEET_ADMIN_TOKEN`.
   It now accepts either worker token.
3. Restart each worker; they read the new `FLEET_WORKER_TOKEN`.
4. When no worker uses the old one, remove it and restart the broker without it:
   `Remove-Secret -Vault fleet -Name FLEET_WORKER_TOKEN_PREVIOUS`.

For a **leaked** token, skip the overlap: replace it and restart everything at once, so the leaked value stops
working immediately. On Cloud Run (phase 4) the tokens live in Secret Manager at a pinned version (ADR 0126), so a
new secret version alone changes nothing: add the version, plan with `-var admin_token_version=<n>` (or the
Grafana pin) and review and apply it, record the number in `$LiveVars` in `scripts/tf-fleet.ps1`, then disable the
leaked version.

### Named worker tokens (ADR 0029)
One token per worker, each with its own clearance, so one can be revoked alone. The broker never holds the tokens,
only their SHA-256 hashes, in a JSON registry (`FLEET_WORKER_TOKENS`). Setting it together with `FLEET_WORKER_TOKEN`,
`_PREVIOUS` or `FLEET_WORKER_CLEARANCE` is an error; without it the single-token setup above still works.
1. `./scripts/new-worker-token.ps1 -Name pc -Clearance footage,derived,open` makes 32 random bytes, stores the token as
   `FLEET_WORKER_TOKEN_PC` in the vault and prints only the entry: `{"name":"pc","sha256":"...","clearance":[...]}`.
   Names are `[a-z0-9-]{1,32}`. The hash is not secret; the token never appears on screen.
2. Registry = `{"tokens": [<entry>, <entry>]}`. Locally, put it in the vault (`Set-Secret -Vault fleet -Name
   FLEET_WORKER_TOKENS`) and run the broker with `-Names FLEET_WORKER_TOKENS,FLEET_ADMIN_TOKEN,...` (no
   `FLEET_WORKER_TOKEN`, no `FLEET_WORKER_CLEARANCE`). On Cloud Run: the secret `fleet-worker-tokens`
   (`infra/gcp/fleet/README.md`, "Named worker tokens").
   A machine with its own `fleet` vault (the laptop) makes its token there and sends only the printed entry; the
   desktop registers it with `./scripts/registry.ps1 add <name> -Clearance ... -Sha256 <hash>` (ADR 0118), so the
   token never leaves that machine.
3. A worker uses its own token: `with-secrets.ps1 -Names FLEET_WORKER_TOKEN_PC -- <worker command>`.
4. **Revoke:** `./scripts/registry.ps1 remove <name>` (ADR 0058) builds the new registry from the version the broker
   serves, never from the vault's `FLEET_WORKER_TOKENS` copy (no longer read; it goes stale), and plans the roll; apply
   the reviewed plan, then the token gets 401. Disable the old secret versions and `Remove-Secret` the vault entry.
   **Rotate one worker:** make a second entry (`-Name pc2`), move the worker, then revoke `pc`.
5. **Scaler tokens (ADR 0034):** `-Role scaler` adds `"role":"scaler"` to the entry. Such a token reads only
   `GET /queue` (counted with its own clearance), and every worker route refuses it. KEDA holds one in its cluster,
   so a leaked scaler token reveals a job count and nothing else. It is revoked like any entry.

## The vault password has a paper copy
The `fleet` vault password has a paper copy (location not recorded here, on purpose). Every new secret with no other
home (for example a restic repository password: lose it and the backups are unreadable) must be added to that paper
copy when it is created. The age private key has its own copy in the password manager (see above).

## sops + age (step 3)
- Your age private key: `%APPDATA%\sops\age\keys.txt` (only your user can read it). **Back it up** in a password
  manager: lose it and every encrypted file is unreadable. The public key is in `.sops.yaml` (safe to commit).
- Create or edit: `sops secrets/k8s-worker.enc.yaml` (opens decrypted in your editor, saves encrypted).
- Decrypt for use: `sops -d secrets/k8s-worker.enc.yaml | kubectl apply -f -` (decrypted text never hits disk).
- Rotate: change the value, re-encrypt, and revoke the old one where it was issued.

## Notebooks (Kaggle, Colab)
Use their built-in secret stores (Kaggle "Add-ons > Secrets", Colab "Secrets" panel). Workers get only a short-lived
worker token from the broker, never cloud keys. Rotate notebook tokens after each run.

## If a secret leaks
1. Revoke or rotate it at the source first (AWS, Google Cloud, Kaggle, Hugging Face, GitHub).
2. Then remove it from history if it was committed; push protection should have stopped it.
3. Note it in docs/learning-log.md: what leaked, how, and which guard you added.
