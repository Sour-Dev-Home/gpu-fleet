# 0029. Named worker tokens

**Status:** Accepted (maintainer, 2026-11-28, Q102; Q106 below)
**Date:** 2026-11-28
**Builds on:** [0011](0011-broker-auth-hardening.md), [0015](0015-data-class-clearance-capabilities.md),
[0019](0019-public-broker-on-cloud-run.md), [0026](0026-telemetry-signals.md).
**Amends:** 0015 and 0026, where clearance was one global setting of the broker.

## Context
The broker had one worker token (plus `_PREVIOUS` during a rotation) and one global `FLEET_WORKER_CLEARANCE`. A
public broker that serves the maintainer's own machines (footage) and volunteers (`open` only) needs a different
clearance per caller, and a way to revoke one caller without touching the others. Two brokers with one token
each would work but doubles the infrastructure for a difference that is only a number of data classes.

## Decision
- **A registry of named worker tokens.** `FLEET_WORKER_TOKENS` holds JSON:
  `{"tokens": [{"name": "pc", "sha256": "<64 hex>", "clearance": ["footage","derived","open"]}]}`.
  The registry holds the SHA-256 of each token, never the token: a leaked environment or secret version is a list
  of hashes of 256-bit random values.
- **Identification.** The broker hashes the presented bearer token and compares the digest with every entry using
  `hmac.compare_digest`, with no early exit. A token that matches nothing gets 401, as does the admin token.
  Plaintext is neither stored nor logged.
- **Clearance per request.** The lease, the presigned-URL guard (`_signable`) and `fleet.jobs.unclaimable` use
  the clearance of the token that made the request. Claimability remembers each declaration together with its
  token's clearance: a job is claimable only if some declaration covers its model, prompt version and data class.
- **Validation, at startup.** Names match `[a-z0-9-]{1,32}` and are unique; the clearance is a non-empty subset
  of the data classes; hashes are 64 lowercase hex and unique; at most 64 entries; no extra keys. A bad registry
  stops the broker before it opens a pool. Errors name the entry, never quote the text. The admin token may not
  also be a registered worker.
- **Observability.** Log lines, spans and metrics carry `token=<name>`: at most one value per registry entry
  (so a bounded metric label). The name is in the `ALLOWED_EXTRAS` of the JSON log, never the token.
- **Legacy mode.** Without `FLEET_WORKER_TOKENS`, `FLEET_WORKER_TOKEN` (+ `_PREVIOUS`) with the global
  `FLEET_WORKER_CLEARANCE` act as entries named `default`: Compose and every older test are unchanged. Setting
  the registry together with any legacy worker variable is a startup error, not a precedence rule.
- **Making a token.** `scripts/new-worker-token.ps1 -Name pc -Clearance footage,derived,open` generates 32 bytes,
  stores the token in the `fleet` vault as `FLEET_WORKER_TOKEN_PC` and prints only the entry with its hash.
- **Cloud Run.** Terraform creates the container of the Secret Manager secret `fleet-worker-tokens` and the
  broker's accessor on it, and never a version (the maintainer adds it from the vault, as for the Grafana token).
  `var.worker_token_registry` (default false) switches the broker's environment from the single token and global
  clearance to the registry; a revision that reads a secret with no version cannot start, hence the flag.
- **Revoking.** Delete the entry from the registry JSON, add a new secret version, roll the revision (apply, or a
  new revision). The next request carrying that token gets 401. A leaked token is therefore revoked by name, with
  no effect on the others.

## Clearance of the maintainer's own tokens
Full clearance (`footage,derived,open`) on the maintainer's own tokens, `pc` and `colab` (the private Colab, Q96), is the
maintainer's choice, consistent with the data rule: footage goes only to the maintainer's own backends. Volunteer
tokens (phase 10) get `open` only.

## Q106: the health route is `/health`
Cloud Run's front end reserves some paths ending in "z" on run.app URLs: `GET /healthz` on the public URL
returns Google's HTML 404 (verified 2026-11-28). The route is now `/health` (204, unauthenticated, no body) in the
app, the startup probe, the Compose healthcheck and the docs; a test asserts that no route path ends in "z".
It supersedes the route name in 0014 and 0021.

## Consequences
- Per request, the broker does one SHA-256 and at most 64 constant-time comparisons: microseconds.
- The rate limit is still shared by all worker tokens: one noisy token can use the others' allowance. A bucket
  per name is the next step if volunteers arrive (phase 10).
- Rotation of a registry entry is "add a second entry for the same person, move them, delete the first"; there
  is no `_PREVIOUS` in registry mode.
- The registry is configuration read once at startup, so a change needs a new revision. Acceptable at this scale;
  a database table would allow revocation without a deploy, at the price of a query per request.
- Claimability is still in memory per instance (ADR 0026), so the single-instance limit stays.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A hashed registry read once at startup | A database table (revocation without a deploy, at a query per request); signed tokens (JWT) | A change needs a new revision; no `_PREVIOUS` in registry mode, so rotation is add, move, delete | Volunteers arrive (phase 10) |
| One broker with a clearance per token | One broker per clearance (double the infrastructure and a second database) | The rate limit is shared by all worker tokens: one noisy token can use the others' allowance | Volunteers arrive: a bucket per name |
| Hashes in the secret | Plaintext tokens | One SHA-256 and at most 64 constant-time comparisons per request (microseconds) | [NEEDS VERIFICATION] |

The amendment on revocation is itself superseded by [0045](0045-pin-the-worker-registry-version.md).

## Alternatives considered
- One broker per clearance: rejected, double the infrastructure and a second database.
- Plaintext tokens in the secret: rejected, a hash makes a leaked secret version useless for logging in.
- Per-token clearance claimed by the worker: rejected, clearance is decided by the broker (0015).
- Signed tokens (JWT) carrying the clearance: rejected for now, revocation needs a deny list anyway and the key
  becomes the thing to protect.

## Amendment (2026-11-29, Accepted by the maintainer): how a revocation reaches the running broker
(Superseded by [0045](0045-pin-the-worker-registry-version.md), which pins the registry's version in Terraform: the
revisit this amendment asked for.)

Cloud Run resolves a secret environment variable pinned to `latest` when an instance starts, so a new registry version
does nothing until a new revision runs. Measured in the live drill: version added 18:30:30 UTC, the old token still
accepted until the roll, 401 at 18:31:30, 16 s after the new revision served. Decision: revocation is a fast,
out-of-band roll, `gcloud run services update ... --update-env-vars ROLLED_AT=<UTC timestamp>` (a bare update is
refused), followed by a reviewed `tf-fleet.ps1` plan and apply that removes the variable. The drill itself used the
name `REGISTRY_ROLLED_AT`; the same follow-up plan removes it. Trade-off: for a few minutes the live service differs
from Terraform. Rejected for now: pinning the registry's version number in Terraform (as `grafana.tf` pins its
secrets), which makes every revocation a reviewed plan with no drift and makes "which registry is live" explicit, but
puts a plan and apply between a leaked token and its 401. Revisit when volunteers (phase 10) make revocations routine.
