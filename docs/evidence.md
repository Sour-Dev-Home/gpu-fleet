# Evidence: every claim, its proof, and how to re-check it

A reviewer should not have to take the README's word for anything. Each row names a claim, where the proof lives
(file and line, ADR, test, learning-log entry or workflow), when it was last verified, and one step to check it again.
Placeholders like `<repo>` stand for the GitHub repository (`gh repo view` names it). "UNVERIFIED" means the repo holds no
proof for that part; it is not a claim.

How to read the dates: a drill or measurement carries the day it happened; a code or test claim carries the date the
row's proof was read or run against `main` (2026-11-29, CI run for commit 8008b38). Line numbers are for that commit
and drift; the test or symbol name is the stable handle.

Test commands. Suites for `broker`, `worker`, `killswitch`: `scripts/check.sh tests` runs all of them (the broker's need
the Postgres test database that script starts). One file of `scripts/tests`:
`uv run -q --no-project --with pytest==9.2.0 pytest -q scripts/tests/<file>`.

## Security

| # | Claim | Proof | Last verified | How to re-check |
|---|---|---|---|---|
| 1 | Workers hold no cloud keys; the broker stores none | [ADR 0002](adr/0002-pull-based-broker.md), [ADR 0025](adr/0025-presigned-urls-and-aws-federation.md), [security.md](security.md) "Workers hold no cloud keys" | 2026-11-29 | `git grep -n -i -E "aws_secret_access_key" -- . ':!docs' ':!*.md'` finds only test fixtures and an env scrub in `broker/tests` |
| 2 | Cloud Run reaches AWS by web identity federation; trust is pinned to the service account's unique ID and our audience | [`broker_role.tf:14-37`](../infra/aws/fleet/broker_role.tf), [`test_aws_broker_role.py:38-70`](../scripts/tests/test_aws_broker_role.py) | 2026-11-29 | `uv run -q --no-project --with pytest==9.2.0 pytest -q scripts/tests/test_aws_broker_role.py` |
| 3 | A real job crossed both clouds with no stored keys: lease to done in about 1.4 s | [learning-log.md:211-215](learning-log.md), [ADR 0025](adr/0025-presigned-urls-and-aws-federation.md) | 2026-11-26 | Repeat the smoke job in [runbook.md](runbook.md) "A Colab run" with the PC worker; read the lease and complete log lines |
| 4 | The broker holds only SHA-256 hashes of worker tokens, one clearance per token | [`registry.py:23-75`](../broker/src/fleet_broker/registry.py), [ADR 0029](adr/0029-named-worker-tokens.md) | 2026-11-29 | `scripts/check.sh tests` (see `broker/tests/test_token_registry.py`) |
| 5 | A revoked token gets 401; two tokens with different clearance get different jobs | [`test_token_registry.py:63`, `:83`](../broker/tests/test_token_registry.py); live: the `colab` token got 401 16 s after the revision roll while `pc` kept working ([runbook.md](runbook.md) "Revoking a worker token") | 2026-11-29 (drilled on the live broker) | `scripts/check.sh tests`; the drill: runbook "Revoking a worker token" |
| 6 | Data class, clearance and capabilities are checked in the one atomic claim; a NULL class counts as footage | [`store.py:94-96`](../broker/src/fleet_broker/store.py), [`test_clearance.py:49-66`](../broker/tests/test_clearance.py), [ADR 0015](adr/0015-data-class-clearance-capabilities.md) | 2026-11-29 | `scripts/check.sh tests`; to see it bite, `uv run --no-project scripts/mutate.py broker/src/fleet_broker/store.py "AND COALESCE(data_class, 'footage') = ANY(%(clearance)s)" "AND TRUE" --pkg broker`, then `git checkout broker/src/fleet_broker/store.py` |
| 7 | Data-plane lock: only the broker role and the admin principal can touch `inputs/*` and `results/*` | [`private-bucket/main.tf:128-147`](../infra/aws/modules/private-bucket/main.tf), [`test_aws_bucket_policy.py:24-52`](../scripts/tests/test_aws_bucket_policy.py), [ADR 0028](adr/0028-phase4-security-review.md), [security.md](security.md) "Data-plane lock" | 2026-11-26 (applied and drilled) | `uv run -q --no-project --with pytest==9.2.0 pytest -q scripts/tests/test_aws_bucket_policy.py` |
| 8 | S3 enforces the signed upload constraints: 403 longer body, 400 other SHA-256, 412 overwrite | [`s3.py:132-141`](../broker/src/fleet_broker/s3.py), [infra/aws/README.md:93](../infra/aws/README.md), [`probe-presign.py`](../scripts/probe-presign.py), [ADR 0025](adr/0025-presigned-urls-and-aws-federation.md) | 2026-11-26 | `aws login --profile fleet`, then the `probe-presign.py` command in infra/aws/README.md; expect three ENFORCED lines |
| 9 | The broker recomputes the result key and answers 422 to a mismatch | [`app.py:544`](../broker/src/fleet_broker/app.py), [ADR 0023](adr/0023-broker-verifies-result-keys.md) | 2026-11-29 | `scripts/check.sh tests` |
| 10 | The store holds the hash of the lease token, so a database read cannot take over leases | [`store.py:112`](../broker/src/fleet_broker/store.py), [ADR 0006](adr/0006-lease-lifecycle.md) | 2026-11-29 | `scripts/check.sh tests` |
| 11 | No secrets, personal data or user paths in git | [`.pre-commit-config.yaml`](../.pre-commit-config.yaml) (gitleaks), [`check_private.py`](../scripts/check_private.py), [secrets.md](secrets.md) | 2026-11-29 | `pre-commit run --all-files` |

## Cost

| # | Claim | Proof | Last verified | How to re-check |
|---|---|---|---|---|
| 12 | Kill switch, budget path: a real billing notification made the public edge answer 403 and a reviewed apply restored it | [ADR 0024:81-87](adr/0024-budget-kill-switch.md): published 19:34:21 UTC, fired 19:34:54, edge 403 at 19:36:39, restored 404 at 19:41:21 | 2026-11-26 | The budget drill in [runbook.md](runbook.md) "The kill switch" (a fake message, same code path) |
| 13 | Kill switch, flood path: a fake open incident removed public access in about 2 minutes | [ADR 0024:88-92](adr/0024-budget-kill-switch.md): `/alert` 200 at 20:57:02, `allUsers` gone 20:58:17, edge 403 at 20:58:31 | 2026-11-26 | The flood drill in [runbook.md](runbook.md) |
| 14 | The switch removes only `allUsers`; the scheduler's invoker binding and other members survive | [`test_core.py:88`, `:96`](../killswitch/tests/test_core.py) | 2026-11-29 | `scripts/check.sh tests` |
| 15 | An instance cap bounds compute under a flood | [`cloudrun.tf:39-43`](../infra/gcp/fleet/cloudrun.tf), [`test_gcp_stack.py:54`](../scripts/tests/test_gcp_stack.py) | 2026-11-29 | `uv run -q --no-project --with pytest==9.2.0 pytest -q scripts/tests/test_gcp_stack.py` |
| 16 | Telemetry is on Grafana Cloud Free; the minute flush is 43,200 requests a month against 2M free | [ADR 0027:15-28](adr/0027-telemetry-destination.md), [research/phase-4.md:139](research/phase-4.md) | 2026-11-26 | Compare the Grafana Cloud usage page with the free limits; `gcloud scheduler jobs describe fleet-telemetry-flush --location us-central1` shows the schedule. Grafana's bill itself: UNVERIFIED in the repo |
| 17 | Compute is $0: local GPU, notebooks, Google Cloud credits; AWS is S3 only | [CLAUDE.md:20](../CLAUDE.md), [decisions.md:68](decisions.md), [ADR 0002](adr/0002-pull-based-broker.md) | 2026-11-29 | `grep -rn "compute" infra/aws/fleet/*.tf` prints nothing (no AWS compute resource); Google's billing report shows what the credits covered. The credit balance (about $296) is quoted in [ADR 0019:13](adr/0019-public-broker-on-cloud-run.md) and is UNVERIFIED here |
| 18 | Cloud SQL is about $9 a month (db-f1-micro $7.30 plus 10 GB $1.70), paid from credits | [`cloudsql.tf:15-16`](../infra/gcp/fleet/cloudsql.tf), [ADR 0021:70](adr/0021-cloud-run-and-cloud-sql-deployment.md), [research/phase-4.md:59-60](research/phase-4.md) (the $7.30 and $1.70 figures, read from the console form) | 2026-11-25 (console price) | Google Cloud billing report, filtered to Cloud SQL. An actual invoice line is UNVERIFIED in the repo |
| 19 | A Colab T4 session costs about 1.87 units an hour (a 12 h session is about 22 of 600 units) | [ADR 0030:14](adr/0030-colab-notebook-workers.md); the measurement is in PR #58 `docs/research/phase-5.md` | 2026-11-28 | Colab, "View resources" shows the balance before and after a session |

## Reliability

| # | Claim | Proof | Last verified | How to re-check |
|---|---|---|---|---|
| 20 | The lease claim is atomic: `FOR UPDATE SKIP LOCKED`, so two workers never take one job | [`store.py:88-100`](../broker/src/fleet_broker/store.py), [learning-log.md:91-92](learning-log.md) (8 threads, 8 claims, never shared) | 2026-11-29 | `scripts/check.sh tests` (`broker/tests/test_store.py`) |
| 21 | Heartbeats renew a lease; the worker beats in the background and retries a blip | [`app.py:528`](../broker/src/fleet_broker/app.py), [`test_heartbeat.py:40`, `:55`](../worker/tests/test_heartbeat.py), [ADR 0004](adr/0004-lease-durations-and-clocks.md) | 2026-11-29 | `scripts/check.sh tests` |
| 22 | An expired lease is re-offered with a new token, so a killed Colab session's jobs recover | [`test_lifecycle.py:114`](../broker/tests/test_lifecycle.py); live: the first Colab run waited about 2.5 min for a dead session's leases to expire (PR #58, `docs/research/phase-5.md`) | 2026-11-29 | `scripts/check.sh tests`; live, see [runbook.md](runbook.md) "A stuck or dead job" |
| 23 | Results are content-addressed and `/complete` is idempotent, so a duplicate run is a harmless overwrite | [`protocol.py:14`](../worker/src/fleet_worker/protocol.py), [`test_app.py:253`](../broker/tests/test_app.py), [ADR 0003](adr/0003-content-addressed-results.md) | 2026-11-29 | `scripts/check.sh tests` |
| 24 | A job dies to `dead` after 3 attempts and an alert fires until a person acts | [`store.py:328`](../broker/src/fleet_broker/store.py), [`test_lifecycle.py:148`](../broker/tests/test_lifecycle.py), [`alerts.yaml:14`](../observability/grafana/alerts.yaml) (live check: [learning-log.md:197-199](learning-log.md)) | 2026-11-25 (live), 2026-11-29 (tests) | `scripts/check.sh tests`; the alert is under Alerting in local Grafana (`compose.obs.yaml`) |
| 25 | A stuck job can be cancelled (idempotent; done or dead jobs answer 409) | [`app.py:419`](../broker/src/fleet_broker/app.py), [`test_cancel.py:79`, `:154`](../broker/tests/test_cancel.py), [ADR 0026](adr/0026-telemetry-signals.md) | 2026-11-29 | `scripts/check.sh tests` |
| 26 | A notebook worker exits on its own: after 15 min idle (`--idle-exit`), and stops claiming after 11 h | [`test_exit_policy.py:49`](../worker/tests/test_exit_policy.py), [ADR 0030](adr/0030-colab-notebook-workers.md); live: idle exit measured 15m07s (PR #58, `docs/research/phase-5.md`) | 2026-11-29 | `scripts/check.sh tests` |

## Supply chain

| # | Claim | Proof | Last verified | How to re-check |
|---|---|---|---|---|
| 27 | Every GitHub Action is pinned to a full commit SHA | [`ci.yml`](../.github/workflows/ci.yml), [`release-worker.yml`](../.github/workflows/release-worker.yml), [ADR 0009](adr/0009-ci-supply-chain.md) | 2026-11-29 | `grep -n "uses:" .github/workflows/*.yml \| grep -v "@[0-9a-f]\{40\}"` prints nothing |
| 28 | CI tools and pre-commit hooks are hash- or SHA-pinned; lockfiles are audited | [`ci.yml:43`, `:79-86`](../.github/workflows/ci.yml), [`test_ci_audit.py:22`](../scripts/tests/test_ci_audit.py), [`.pre-commit-config.yaml`](../.pre-commit-config.yaml), [ADR 0022](adr/0022-container-hardening-and-pinned-ci-tools.md) | 2026-11-29 | `uv run -q --no-project --with pytest==9.2.0 pytest -q scripts/tests/test_ci_audit.py` |
| 29 | Dependabot waits 7 days before proposing a bump | [`dependabot.yml:10`](../.github/dependabot.yml) | 2026-11-29 | `grep -n cooldown .github/dependabot.yml` |
| 30 | The worker wheel is built by this repository's workflow and carries a signed build-provenance attestation (SLSA) | [`release-worker.yml:84`](../.github/workflows/release-worker.yml), [ADR 0030](adr/0030-colab-notebook-workers.md), [`test_release_worker.py`](../scripts/tests/test_release_worker.py) | 2026-11-29 (verified, exit 0, on `worker-v0.0.1`) | `gh release download worker-v0.0.1 -R <repo> -p "*.whl" -p "*.sha256"`, then `gh attestation verify fleet_worker-0.0.1-py3-none-any.whl -R <repo>` and `sha256sum -c fleet_worker-0.0.1-py3-none-any.whl.sha256` |
| 31 | Only admins can create, move or delete `worker-v*` tags (a tag publishes a release) | [ADR 0030:60-64](adr/0030-colab-notebook-workers.md); the ruleset itself lives in GitHub settings, not in the repo | 2026-11-29 (ruleset "worker releases": active, rules creation, update, deletion, non-fast-forward) | `gh api repos/<repo>/rulesets --jq '.[] \| {name,enforcement}'` |

## Quality

| # | Claim | Proof | Last verified | How to re-check |
|---|---|---|---|---|
| 32 | Test counts on `main` (CI run for 8008b38): broker 476, worker 269, killswitch 77, scripts 235 (1,057 in all) | CI log of that run; [`ci.yml:69`](../.github/workflows/ci.yml) | 2026-11-29 | `gh run view 46222137935 -R <repo> --log \| grep -E "(broker\|worker\|killswitch\|scripts): [0-9]+ passed"`, or `scripts/check.sh tests` |
| 33 | Tests are checked by breaking the code on purpose (mutation testing) | [`scripts/mutate.py`](../scripts/mutate.py) (verdict CAUGHT / SURVIVED), [`test_mutate.py`](../scripts/tests/test_mutate.py), gaps it found: [learning-log.md:82-83](learning-log.md) | 2026-11-29 | The command in row 6; expect `CAUGHT`. A run keeps no ledger of mutants: the count of mutants tried is UNVERIFIED |
| 34 | Terraform is validated, linted and scanned in CI | [`ci.yml:44-63`](../.github/workflows/ci.yml) | 2026-11-29 | `gh run view 46222137935 -R <repo>` lists the steps and their results |

## Pipeline (added 2026-12-18)

Rows 1-34 were last read against `main` on 2026-11-29 (the dates in their column) and were not re-read for this
addition. Rows 35-40 are measurements from the learning log, dated the day the log entry was written. They point to the
entry by its heading, because line numbers drift. Nothing here is a claim about code that the repo cannot show.

| # | Claim | Proof | Last verified | How to re-check |
|---|---|---|---|---|
| 35 | The model, not the input, limits event descriptions: on a 150-event chapter 1 key (64-event action subset), blind-judged recall was Opus 5.5 83%, Sonnet 5.5 75%, Haiku 5.5 67%, the local 8B 56% | [learning-log.md](learning-log.md) "2026-12-10: the model, not the input, limits event descriptions", [`research/2026-12-10-pass1-model-comparison.md`](research/2026-12-10-pass1-model-comparison.md), [ADR 0104](adr/0104-shot-descriptions-by-sonnet-through-claude-code.md) | 2026-12-10 | Read the research note's tables. Judges differ by about 5 points on identical text, so only compare numbers from one judge |
| 36 | Sonnet through Claude Code described 155 of 155 shot pieces in 27 minutes with no failures (1,558 frames), and missed the ship rule (78% recall) on s006 and s007 at 73% | [learning-log.md](learning-log.md) "2026-12-10 (later): descriptions by Sonnet through Claude Code, shipped as v1" | 2026-12-10 | Read the entry; the run's token counts are in it |
| 37 | v7 made every movie cue fit its gap: v6 to v7 on three movie scenes took cues from 53 to 38, fragments from 16 to 0 and cues over their gap from 4 to 0 | [learning-log.md](learning-log.md) "2026-12-18: movie cues that are whole sentences and fit their gap", [ADR 0114](adr/0114-pass2-v7-movie-cues-are-full-sentences-and-a-cue-too-small-for-one-joins-its-neighbour.md) (partly superseded by 0115) | 2026-12-18 | Read the entry; the cue tests are `worker/tests/test_pass2_cue_merge.py` and `worker/tests/test_pass2_cue_time.py` |
| 38 | The v8 re-run of chapter 1 (8 scenes, Sonnet via Claude Code) wrote 69 movie cues with 0 merges, 0 fragments and every cue one sentence | [learning-log.md](learning-log.md) "2026-12-18: pass 2 v8, cues at their shot", [ADR 0115](adr/0115-pass2-v8-movie-cues-at-their-shot-one-per-moment-setup-only-cards.md) | 2026-12-18 | Read the entry's per-scene table. The outputs are derived text and stay off the repo, so only the counts are public |
| 39 | Chapter 1's first export could not have been played by the mod: its own parser read 8 of 8 scenes under the wrong name, and skipped 64 movie descriptions of a type it ignores. The export now also writes the mod's folder layout | [learning-log.md](learning-log.md) "2026-12-16: chapter 1 exported, and the mod could not have played any of it", [ADR 0113](adr/0113-the-export-writes-a-folder-the-mod-can-read.md) | 2026-12-16 | Read the entry; re-run the export and read one file with the mod's parser |
| 40 | A flaky save was a real fault: the swap of a temporary file failed 8 times in 60 runs on a branch and 0 in 60 on main, which looked like the branch's fault, until main's code failed 2 in 30 too; after one `files.replace` with five tries over 1 s, 60 of 60 passed | [learning-log.md](learning-log.md) "2026-12-16: a save that Windows sometimes refuses", [`review/tests/test_files.py`](../review/tests/test_files.py) | 2026-12-16 | `scripts/check.sh tests`, or run `review/tests/test_files.py` alone |
