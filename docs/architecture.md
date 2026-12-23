# Architecture: trust boundaries

Where each part of the fleet runs, which **data classes** may cross which boundary, and how each crossing is
authenticated. Terms are those of [GLOSSARY.md](../GLOSSARY.md). The reasoning behind each choice is in
[decisions.md](decisions.md) and the [ADRs](adr/README.md); this page only draws the result.

**Data classes** (GLOSSARY.md, "Data class"): `footage` (video, audio or frames from the game), `derived` (text produced
from the game or its footage: descriptions, the script table, the story bible) and `open` (material that may be shared).
Every job states one; the broker decides which classes a token may receive (its **clearance**), the worker never does
([ADR 0015](adr/0015-data-class-clearance-capabilities.md)).

## Diagram

```mermaid
%%{init: {"theme": "base", "themeVariables": {"background": "#fbf8f1", "primaryColor": "#fbf8f1", "primaryTextColor": "#1f1b16", "primaryBorderColor": "#1f1b16", "lineColor": "#1f1b16", "clusterBkg": "#fbf8f1", "clusterBorder": "#1f1b16", "edgeLabelBackground": "#fbf8f1", "fontFamily": "Georgia, serif"}}}%%
flowchart LR
  subgraph PCZ["Zone A: maintainer's PC (full trust)"]
    ENQ["fleet-enqueue and fleet-progress<br/>admin and viewer tokens"]
    PCW["worker 'pc'<br/>clearance: footage, derived, open"]
    LW["worker on the maintainer's laptop<br/>clearance: footage, derived, open"]
    REV["review app<br/>127.0.0.1 only, data off-repo"]
    TOOLS["Terraform and Ansible<br/>maintainer's own logins"]
  end

  subgraph HOME["Zone B: homelab on Proxmox (maintainer's LAN)"]
    HW["worker VMs 'homelab'<br/>clearance: open"]
    PVE["Proxmox API<br/>reachable from the LAN only"]
  end

  subgraph NB["Zone C: maintainer's own Colab session"]
    CW["worker 'colab2'<br/>clearance: footage, derived, open (verified by the maintainer, 2026-12-05)<br/>clips in /tmp only"]
  end

  subgraph GCP["Zone D: Google Cloud (maintainer's project)"]
    BRK["broker on Cloud Run<br/>public URL, app tokens<br/>clearance check in the claim"]
    SQL[("Cloud SQL<br/>job store")]
    JOB["Cloud Run job 'gpujob'<br/>clearance: open"]
    GKE["GKE pods and KEDA<br/>clearance: open"]
    KS["budget alert to kill switch"]
  end

  subgraph AWS["Zone E: AWS (coordination only)"]
    S3[("coordination bucket<br/>inputs/class/hash<br/>results/class/key")]
    STS["STS federation<br/>role fleet-broker"]
  end

  subgraph VOL["Zone F: contributors' machines (invited, open only)"]
    VW["workers<br/>clearance: open, max 1 lease"]
  end

  subgraph OBS["Zone G: Grafana Cloud Free"]
    GRAF["telemetry<br/>counts, no job content"]
  end

  ENQ -- "E1 POST /jobs<br/>admin token, any class" --> BRK
  ENQ -- "E2 upload inputs<br/>own AWS login" --> S3
  PCW -- "E3 lease, heartbeat, complete<br/>named token, HTTPS out" --> BRK
  CW -- "E3" --> BRK
  LW -- "E3" --> BRK
  HW -- "E3" --> BRK
  JOB -- "E3" --> BRK
  GKE -- "E3" --> BRK
  VW -. "E3" .-> BRK
  BRK -- "E4 job rows<br/>sidecar proxy, IAM login" --> SQL
  BRK -- "E5 Google ID token<br/>no stored AWS key" --> STS
  STS -. "1 h session" .-> BRK
  PCW -- "E6 presigned GET and PUT<br/>10 and 5 minutes" --> S3
  CW -- "E6" --> S3
  LW -- "E6" --> S3
  HW -- "E6 open only" --> S3
  JOB -- "E6 open only" --> S3
  GKE -- "E6 open only" --> S3
  VW -. "E6 open only" .-> S3
  GKE -- "E7 GET /queue<br/>scaler token, counts only" --> BRK
  KS -- "E8 removes public access" --> BRK
  BRK -- "E9 OTLP write-only token" --> GRAF
  PCW -- "E9" --> GRAF
  %% edge order (0-based): 0 E1; 1 E2; 2-7 workers to BRK (7 = VW, planned); 8 BRK-SQL; 9 BRK-STS; 10 STS-BRK;
  %% 11-16 workers to S3 (16 = VW, planned); 17 E7; 18 E8; 19-20 E9; 21 E10; 22 PVE-HW; 23 E11
  TOOLS -- "E10 Proxmox API token<br/>TLS, least privilege" --> PVE
  PVE -. "creates VMs" .-> HW
  TOOLS -- "E11 SSH key" --> HW

  classDef planned stroke-dasharray: 5 4
  class VW planned
  style VOL stroke-dasharray: 5 4
  linkStyle default stroke:#1f1b16,stroke-width:1px
  linkStyle 0,1,2,3,4,5,6,7,9,11,12,13,14,15,16,19,20,21,23 stroke:#b83a14,stroke-width:1px
```

Accent colour (`#b83a14`) marks an authenticated call that crosses a trust boundary; ink lines stay inside one zone or
carry no job data. A dashed frame and dashed arrows are planned, not built (zone F: phase 10, contributor mode, is still
unchecked in [phases.md](phases.md) (line 39); the design is [0044](adr/0044-contributor-mode.md)).

Every worker edge points outward: a worker opens connections and never accepts one
([ADR 0002](adr/0002-pull-based-broker.md)). The presigned links in E6 are signed by the broker (zone D) with its
federated AWS role, so no worker holds a cloud key. Colab has no edge to the cloud beyond what is drawn. The review app
listens on `127.0.0.1` only, but it has outward edges since ADR 0069 and 0110: it signs uploads and downloads through two
admin-only broker routes, and the steps it starts reach Anthropic (see the paragraph below the legend) and, for backups,
the homelab and a private bucket; they are in "Crossings not drawn".

## Legend

- Solid arrow: a network call that exists today, labelled with the edge number used in the table below.
- Dotted arrow: either a planned call (the zone F edges, which are accent too) or a consequence (credentials returned,
  VMs created) that carries no job data (ink).
- Accent arrow: an authenticated call that crosses a trust boundary. Ink arrow: a call within one zone, or one that
  carries no job data. E7 is authenticated but runs inside zone D, so it is ink; E4 and E8 are likewise inside zone D.
- A zone is where code runs and who controls the machine. The rule for footage is who **controls the machine**, not
  who owns the hardware ([ADR 0039](adr/0039-pass-1-footage-jobs.md), Q150).
- "Clearance" is what the broker's token registry grants a named token ([ADR 0029](adr/0029-named-worker-tokens.md)).

## Clearance by backend

| Backend (token) | Zone | Clearance | Source |
|---|---|---|---|
| `pc` | A | footage, derived, open | [0029](adr/0029-named-worker-tokens.md) "Clearance of the maintainer's own tokens" |
| laptop worker | A | footage, derived, open | Footage: joined as a third footage worker ([learning-log](learning-log.md), registry version 13); derived: [0067](adr/0067-pass2-v2-typed-entries-dialogue-importance-bible.md) ("a maintainer backend, so `derived` data may go there") |
| `colab2` | C | footage, derived, open | Per [0039](adr/0039-pass-1-footage-jobs.md) (Q157), line 78-79; [decisions.md](decisions.md) line 116. Verified against the deployed registry by the maintainer, 2026-12-05 |
| `homelab` | B | open | [0036](adr/0036-homelab-workers-on-proxmox.md) line 78 |
| `gpujob` (Cloud Run job) | D | open | [0033](adr/0033-cloud-run-job-backend.md) (Q107) |
| GKE worker token | D | open | [0035](adr/0035-gke-autopilot-per-session.md) line 66 |
| contributor invites | F | open, one lease at a time | [0044](adr/0044-contributor-mode.md) |
| `scaler`, `viewer` | n/a | no job data: counts and names only | [0034](adr/0034-kubernetes-workers-scaled-by-keda.md), [0038](adr/0038-batches-and-progress-view.md) |

`derived` jobs go only to `pc`, the laptop and `colab2` today. Outside the broker, `fleet-describe` sends frames and
`fleet-pass2 run` sends one scene's derived text to Anthropic ([0104](adr/0104-shot-descriptions-by-sonnet-through-claude-code.md),
[0106](adr/0106-pass2-written-by-sonnet-through-claude-code.md)). The broker's own AWS role can read and write `open` and `footage`
prefixes and has no access to the `derived` prefix ([0043](adr/0043-broker-role-signs-footage.md)).
[NEEDS VERIFICATION: how a `derived` job's input and result would reach `colab2` through a broker that cannot sign
`derived` links; no ADR or test I read describes that path. Pass 2 is built, but it runs as `fleet-pass2 run` on one
machine, not as a fleet job (runbook, "Pass 2 v2: the runner").] The cast suggestions of
[0112](adr/0112-claude-suggests-who-is-in-a-movie-scene.md) send a movie scene's shot descriptions to Anthropic the same way.
Three more steps send derived text there: the reference-set judge
([0134](adr/0134-sonnet-judges-drafts-against-an-approved-reference-set.md)), `fleet-pass2 timing`
([0145](adr/0145-a-movie-cue-is-timed-by-what-is-on-screen.md), Proposed) and `fleet-pass2 check`
([0146](adr/0146-a-movie-card-reaches-the-mod-once-its-cues-passed-a-check.md), Proposed). The last two also send frames.
`CLAUDE.md` ("Decisions already made") lists what each one sends.

## Boundary crossings

| Edge | Crossing | Data class allowed | Authentication | Source |
|---|---|---|---|---|
| E1 | PC to broker (internet) | any: the admin registers jobs; the input bytes do not travel here, only a hash | admin bearer token, separate from worker tokens, constant-time compare | [0011](adr/0011-broker-auth-hardening.md); public URL `infra/gcp/fleet/cloudrun.tf:276-288` |
| E2 | PC to AWS bucket | any (inputs under `inputs/<class>/<sha256>`); footage inputs expire after 14 days | the maintainer's own AWS login (no stored keys); bucket data lock exempts only that principal and the broker role | [0031](adr/0031-fleet-enqueue-upload-inputs.md); [0028](adr/0028-phase4-security-review.md); `infra/aws/fleet/main.tf:14-16`; `infra/aws/modules/private-bucket/main.tf:162` |
| E3 | any worker to broker (internet) | whatever the token's clearance covers, checked inside the one atomic claim; the worker's own claim of a class is ignored | named worker token, stored as a SHA-256 hash in a registry; lease token (hash stored) proves ownership | [0002](adr/0002-pull-based-broker.md); [0015](adr/0015-data-class-clearance-capabilities.md); [0029](adr/0029-named-worker-tokens.md); [0006](adr/0006-lease-lifecycle.md); checked in `broker/src/fleet_broker/app.py:181-208` (`_worker_checker`) via `broker/src/fleet_broker/registry.py:127-137` (`identify`, SHA-256 digest, constant-time compare); registry wired in by `infra/gcp/fleet/cloudrun.tf:88-113` |
| E4 | broker to Cloud SQL | job rows, never input or result bytes (those live in S3) | Auth Proxy sidecar with IAM login, no password in a secret | [0021](adr/0021-cloud-run-and-cloud-sql-deployment.md); [0020](adr/0020-postgres-job-store.md) |
| E5 | broker (Google Cloud) to AWS STS | none: it only obtains a 1 hour role session | Google ID token for a pinned audience, `AssumeRoleWithWebIdentity`; trust checks the service account's unique ID (`sub`, `aud`) and our audience (`oaud`); no stored AWS key | [0025](adr/0025-presigned-urls-and-aws-federation.md); `infra/aws/fleet/broker_role.tf:13-36`; `broker/src/fleet_broker/federation.py:71` |
| E6 | worker to S3 (internet) | `open` for every backend; `footage` and `derived` only for tokens cleared for them (derived: not signable today, because the broker's role signs footage only, [ADR 0043](adr/0043-broker-role-signs-footage.md)). The broker also refuses to sign for a class outside the requesting token's clearance (403 `data_class_not_signable`) | presigned GET (10 min) and PUT (5 min), signed per lease for that job's own keys; PUT pinned to length, SHA-256 and no-overwrite; `/complete` HEADs the object | [0025](adr/0025-presigned-urls-and-aws-federation.md); [0043](adr/0043-broker-role-signs-footage.md); `broker/src/fleet_broker/s3.py:31-32` |
| E7 | KEDA (GKE) to broker | none: queue counts for the scaler token's own clearance | `scaler` role token, 401 on worker routes; worker tokens get 401 on `/queue` | [0034](adr/0034-kubernetes-workers-scaled-by-keda.md); `k8s/worker/trigger-auth.yaml:1`, `k8s/worker/scaledjob.yaml:78-79` |
| E8 | budget alert to broker access | none (control signal) | Pub/Sub push to a private Cloud Run service that removes `allUsers` from the broker's invoker role; reset by `terraform apply` | [0024](adr/0024-budget-kill-switch.md); [0028](adr/0028-phase4-security-review.md); `infra/gcp/fleet/killswitch.tf:1-7` |
| E9 | broker and PC worker to Grafana Cloud | none: metrics, logs and traces; worker names, never tokens or job content (`detail` strings are code-plus-counts) | write-only token per source, 90-day expiry; broker's read through Secret Manager | [0027](adr/0027-telemetry-destination.md); [0026](adr/0026-telemetry-signals.md); [0039](adr/0039-pass-1-footage-jobs.md) (`/fail` detail) |
| E10 | PC (Terraform) to Proxmox API | none: infrastructure control | API token with a least-privilege role, TLS 1.3 verified against a real certificate | [0036](adr/0036-homelab-workers-on-proxmox.md); TLS 1.3 minimum: `infra/homelab/versions.tf:28` (`min_tls`); skip-verify is the variable `proxmox_insecure`, `infra/homelab/variables.tf:26-27`, default false per its description and wired at `versions.tf:27` (`infra/homelab/main.tf:12` is only the VM resource) |
| E11 | PC (Ansible) to homelab VMs | none: configuration, and the worker's token is written to the VM | ed25519 key with a passphrase kept in WSL; firewall rule allows SSH only from the LAN | [0036](adr/0036-homelab-workers-on-proxmox.md); `ansible/roles/fleet_worker/templates/env.j2:4`; `ansible/roles/firewall/tasks/main.yml:14` |

Other facts the diagram relies on:

- Cloud Run job has no inbound path and Kubernetes worker pods have `ingress: []` and egress to DNS and TCP 443 only
  (`k8s/worker/networkpolicy.yaml:11-21`, [0034](adr/0034-kubernetes-workers-scaled-by-keda.md)).
- The GKE control plane is reachable only through its IAM-checked DNS endpoint
  (`infra/gcp/gke/main.tf:35,51`, [0035](adr/0035-gke-autopilot-per-session.md)).
- Colab: the token lives in Colab Secrets and reaches only the worker process; footage clips go to `/tmp`, are deleted
  after each job and never touch Drive ([0030](adr/0030-colab-notebook-workers.md), [0039](adr/0039-pass-1-footage-jobs.md)).
- The review app binds to `127.0.0.1` and its corrections log stays outside the repo
  (`review/src/fleet_review/cli.py:18`, [0046](adr/0046-local-review-app-and-corrections-log.md)).
- The kill switch stops the Cloud Run job through the worker: a 403 from the broker makes the worker exit
  ([0033](adr/0033-cloud-run-job-backend.md)).

## Crossings not drawn (to keep the figure readable)

These cross a boundary too but are left off the diagram: they carry no job data and no worker is involved.

| Crossing | Authentication | Source |
|---|---|---|
| Terraform state in the AWS bucket (PC to AWS, zone A to E), four stacks | the maintainer's own AWS login; no key in the repo | `backend "s3"` at `infra/aws/fleet/versions.tf:17`, `infra/gcp/fleet/versions.tf:13`, `infra/gcp/gke/versions.tf:13`, `infra/homelab/versions.tf:13` |
| Terraform and the maintainer's tools to Google Cloud and AWS | the maintainer's own logins (the providers read the CLI login) | the same stacks; [NEEDS VERIFICATION]: provider blocks not opened, only the `backend` lines |
| Image pulls from Artifact Registry: the broker and the Cloud Run job (zone D, same project) and GKE nodes | Cloud Run: the service's image reference, `infra/gcp/fleet/cloudrun.tf:63`, `infra/gcp/fleet/job.tf:90` ([NEEDS VERIFICATION]: which identity pulls, not read); GKE: node service account holds `roles/artifactregistry.reader` on the one repository | repository `infra/gcp/fleet/main.tf:33`; reader grant `infra/gcp/gke/main.tf:27-32` |
| CI and release workflows (`ci.yml`, `release-worker.yml`) | no cloud: CI has `contents: read` and builds images without pushing (`ci.yml:7-8`, `ci.yml:91`); the release job uses the GitHub token and a Sigstore OIDC token to attest and publish the wheel to GitHub, nothing else | `.github/workflows/ci.yml:7-8,91`; `.github/workflows/release-worker.yml:70-91` |
| Review app to broker (zone A to D): `POST /inputs/upload-urls` and `POST /results/download-urls`, so the PC needs no AWS login for a chapter run; the bytes then go straight to S3 by the signed URLs | admin token read live from Secret Manager; the broker role gained `s3:PutObject` on `inputs/open/*` and `inputs/footage/*` | [0069](adr/0069-runner-broker-signed-admin-transfers.md), [0110](adr/0110-a-chapter-runs-from-fleet-review-one-step-at-a-time.md) |
| Review backups (zone A to the homelab and to a private Google Cloud bucket): restic, encrypted; the video goes to the homelab pool only | SFTP key to an SFTP-only container; the small files through an impersonated service account | [0060](adr/0060-review-backups-restic-tank-gcs.md) |
| Export to the mod: `<chapter>/scene-cards/<event>/`, copied by hand into the mod's folder | none: a local copy, no network | [0113](adr/0113-the-export-writes-a-folder-the-mod-can-read.md), runbook "A chapter through pass 2 v2" step 6 |
| Telemetry flush `POST /telemetry/flush`, Cloud Scheduler to broker (zone D, inside Google Cloud but over the public URL) | Google ID token of the `fleet-scheduler` service account, audience pinned; the broker also accepts the admin token ([ADR 0027](adr/0027-telemetry-destination.md)) | `infra/gcp/fleet/grafana.tf:156-186`; checked at `broker/src/fleet_broker/app.py:211-225` |

## Trade-offs

Only choices where an ADR states the alternatives or costs. "Revisit when" is quoted from the ADR or the decisions
page; where they state none it says so.

| Design fact | Chosen | Rejected | Given up | Revisit when | Source |
|---|---|---|---|---|---|
| Workers reach the broker, never the cloud | Pull over outbound HTTPS; presigned URLs | Workers reading SQS directly (needs AWS credentials on notebooks); push to workers (NAT) | The broker is a dependency every worker needs, so it must stay small and cheap when idle | Not stated in the ADR | [0002](adr/0002-pull-based-broker.md) |
| Who may see footage | Clearance per token, checked in the broker's claim query | One queue per data class with provider IAM (stronger: a bug cannot leak footage); worker-declared clearance | Enforcement is our own query, so a bug there could widen access (hence its own tests and mutation checks) | If the broker moves to a managed queue | [0015](adr/0015-data-class-clearance-capabilities.md) |
| Broker exposure | Public URL with app tokens | Cloud Run IAM auth (workers would need Google credentials, which blocks notebooks and volunteers) | Every request from the internet reaches the app; unauthenticated requests are still billed | Private broker deferred to phase 10 (Q39, Q65) | [0019](adr/0019-public-broker-on-cloud-run.md); [decisions.md](decisions.md) Security |
| Google Cloud to AWS | Web identity federation, one-hour sessions | Long-lived AWS keys in Secret Manager | A stolen Google identity plus federation can still act as the role for up to an hour | Not stated in the ADR | [0019](adr/0019-public-broker-on-cloud-run.md); [0025](adr/0025-presigned-urls-and-aws-federation.md) |
| Broker's AWS role and footage | One role also signs `footage` links | A separate footage-only role (smaller blast radius, but a second federation, per-class signer code and a deploy) | A stolen broker identity could read footage clips under 14 days old and pass 1 results; `derived` stays out of reach | Not stated in the ADR | [0043](adr/0043-broker-role-signs-footage.md) |
| One broker for all clearances | Named-token registry with per-token clearance | One broker per clearance (double the infrastructure, second database); signed JWT tokens (revocation needs a deny list) | Registry changes are a reviewed Terraform plan, not a quick command | Not stated in the ADR | [0029](adr/0029-named-worker-tokens.md); [0045](adr/0045-pin-the-worker-registry-version.md) |
| Cost flood protection | Instance cap, 100% budget kill switch, 4xx alert | Disabling billing (hard to reverse); scaling the broker to zero (still bills requests) | Budget data lags by hours, so the switch caps damage but does not stop the first dollar; drilling makes the broker unreachable for about a minute | Not stated in the ADR | [0024](adr/0024-budget-kill-switch.md); [0028](adr/0028-phase4-security-review.md) |
| Database access from Cloud Run | Auth Proxy sidecar with IAM login | Cloud SQL Python connector (code change); password in Secret Manager | A second process per instance (more memory), one more image to bump by hand, and a public Cloud SQL IP that scanners flag (accepted) | Not stated in the ADR | [0021](adr/0021-cloud-run-and-cloud-sql-deployment.md) |
| Autoscaler's view | A `scaler` role that reads only `GET /queue` | Giving KEDA a worker token; a `?clearance=` parameter (a scaler could probe other classes) | One more token role to rotate | Not stated in the ADR | [0034](adr/0034-kubernetes-workers-scaled-by-keda.md); [decisions.md](decisions.md) Security |
| GKE control plane | DNS endpoint only, IAM-checked | Public IP with authorized networks (breaks when the home IP changes); public IP open to all | Access requires IAM-aware client setup | Not stated in the ADR | [0035](adr/0035-gke-autopilot-per-session.md) (Q121) |
| Cloud Run job and the kill switch | The switch stops the job through the worker's fatal 403 | Cancelling executions (needs a new IAM permission and code) | Up to one task timeout can still run, about $1 on an L4 | Not stated in the ADR | [0033](adr/0033-cloud-run-job-backend.md); [decisions.md](decisions.md) Security |
| Proxmox API token | Least-privilege role; TLS via a real certificate | Trusting Proxmox's CA on Windows; `insecure = true` | Accepted risk: the token can allocate volumes in the shared thin pool (denial of service, not an escape) | A separate thin pool for the fleet "if that ever matters" | [0036](adr/0036-homelab-workers-on-proxmox.md) |

Two rows rest on facts the ADRs mark as unverified (the exact cost lines in [0021](adr/0021-cloud-run-and-cloud-sql-deployment.md)
and [0024](adr/0024-budget-kill-switch.md)); the table does not repeat the numbers.

## Figure spec

Input for redrawing the diagram as a hand-made figure. Zones are frames with an uppercase kicker; components are
boxes (name in code font, note lines of at most 22 characters); solid is built, dashed is planned. Accent arrows are
boundary crossings that carry authentication (in the Mermaid, E4, E7, E8 and the dotted arrows are ink).

**Zones**

| Zone | Kicker | Style |
|---|---|---|
| A | MAINTAINER'S PC · FOOTAGE STAYS HERE | solid |
| B | HOMELAB · OPEN JOBS ONLY | solid |
| C | OWN COLAB · FOOTAGE OK | solid ([NEEDS VERIFICATION]: footage clearance is per ADR 0039 (Q157), not pinned in infra or ansible; check the deployed registry before printing this kicker) |
| D | GOOGLE CLOUD · CREDITS | solid |
| E | AWS · COORDINATION ONLY | solid |
| F | CONTRIBUTORS · OPEN ONLY | dashed (phase 10) |
| G | GRAFANA CLOUD · COUNTS ONLY | solid |

**Components**

| Zone | Name | Note lines | State |
|---|---|---|---|
| A | `fleet-enqueue` | admin token / registers jobs | built |
| A | `worker pc` | footage, derived, open | built |
| A | `worker laptop` | footage, derived, open | built |
| A | `fleet-review` | 127.0.0.1 only | built |
| A | `terraform, ansible` | own logins | built |
| B | `worker homelab` | open only | built |
| B | `proxmox api` | LAN only | built |
| C | `worker colab2` | clips in /tmp only | built |
| D | `broker` | Cloud Run, public URL / clearance in claim | built |
| D | `cloud sql` | job rows only | built |
| D | `gpujob` | Cloud Run job / open only | built |
| D | `gke workers, keda` | per session / open only | built |
| D | `kill switch` | budget alert / drops public access | built |
| E | `bucket` | inputs and results / by data class | built |
| E | `sts role` | fleet-broker / 1 h sessions | built |
| F | `contributor worker` | open only / 1 lease | planned (phase 10) |
| G | `telemetry` | no job content | built |

**Edges**

| # | From | To | Label | Crosses boundary | Auth |
|---|---|---|---|---|---|
| E1 | `fleet-enqueue` | `broker` | register job | yes | admin token |
| E2 | `fleet-enqueue` | `bucket` | upload input | yes | own AWS login |
| E3 | each worker | `broker` | lease + heartbeat | yes | named token |
| E4 | `broker` | `cloud sql` | job rows | no | IAM login |
| E5 | `broker` | `sts role` | OIDC token | yes | no stored key |
| E6 | each worker | `bucket` | presigned GET/PUT | yes | signed URL |
| E7 | `keda` | `broker` | queue depth | no (same zone, over HTTPS) | scaler token |
| E8 | `kill switch` | `broker` | drop public access | no | IAM edit |
| E9 | `broker`, `worker pc` | `telemetry` | OTLP | yes | write-only token |
| E10 | `terraform` | `proxmox api` | VM plan | yes | API token |
| E11 | `ansible` | `worker homelab` | configure | yes | SSH key |
