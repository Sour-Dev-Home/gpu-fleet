# 0033. A Cloud Run job backend, CPU first; the kill switch stops it through the worker

**Status:** Accepted (maintainer, 2026-11-29, Q107-Q114)
**Date:** 2026-11-29
**Builds on:** [0002](0002-pull-based-broker.md), [0024](0024-budget-kill-switch.md), [0029](0029-named-worker-tokens.md),
[0030](0030-colab-notebook-workers.md).

## Context
Phase 6 adds a backend that the maintainer owns and that scales to zero: a Cloud Run **job**. A job has no URL. Each
execution runs N tasks, and a task is one container that runs until it exits; billing stops when it does. Because
workers pull (ADR 0002), a task is just another worker: it leases from the public broker until the queue is empty, and
then exits. The broker does not change.

Facts checked on 2026-11-29:
- L4 GPUs on jobs need 4 vCPU and 16 GiB, with one GPU per task.
- The GPU likely bills the card, not the welcome credit: the credit covers only "services covered by the Free Trial",
  and GPUs were restricted in the trial.
- The docs say a project's first L4 deploy is automatically granted 3 GPUs. This one was not: the console test job
  failed with "You do not have quota for using GPUs without zonal redundancy".
- Google then **refused** a request for 1 L4 (without zonal redundancy, us-central1, us-east4 or europe-west1).

## Decision
- **`open` jobs only (Q107).** The job leases from the existing cloud broker with its own named token, `gpujob`,
  cleared for `open`. The token is kept in its own Secret Manager secret, which only the job's account can read. A path
  for footage and derived text on the maintainer's own Google Cloud is a later decision with its own ADR (ADR 0025's
  "own-backend role").
- **Started by hand (Q108):** `gcloud run jobs execute fleet-job`, like an attended Colab batch. The job's definition
  is in Terraform (`infra/gcp/fleet/job.tf`). Starting it from the backlog waits for phase 7 (KEDA).
- **Three exits per task (Q109):**
  - `--idle-exit 2m`
  - `--stop-claiming-after 50m`
  - a 1 h task timeout, the backstop for a worker that hangs inside a call

  Each execution runs one task (parallelism 1) with no Cloud Run retries: the broker already retries a job whose lease
  expires.
- **Zonal redundancy off (Q111),** for a GPU task. It is cheaper, and it is the only quota that was asked for.
- **CPU first (Q112).** The job runs the `echo` runner on 1 vCPU and 512 MiB. `job_gpu` gives each task an L4 once
  quota exists, and `job_region` moves the job if quota is granted elsewhere. The quota is to be asked for again two to
  four weeks later, with real executions behind the request.
- **The model in the job waits for the GPU (Q114).** How the weights get into a task (baked into the image, a
  Cloud Storage volume, or pulled at start) depends on GPU cold starts, which CPU cannot measure. It becomes step 6b
  once quota is granted; phase 6 closes on the CPU pipeline.
- **The kill switch reaches the job through the worker, not through Cloud Run (Q113; this replaces Q110's "cancel
  running executions").** The chain:
  1. The switch removes public access.
  2. Google's front end answers every worker request with a 403.
  3. The worker treats it as fatal (ADR 0007 "stop loudly"): at once when idle, or after the job in hand.
  4. The container exits, and the task ends.

  `worker/tests/test_killswitch_exit.py` makes this a contract: if a 403 were ever retried like a 503, it fails, and a
  mutation check confirms that. The same 403 stops the PC, Colab and volunteer workers too.

## Consequences
- The job's account has no project roles, only `secretAccessor` on its own token. The Cloud Run service agent pulls
  the image.
- The job needs a worker image in Artifact Registry, which has a 0.5 GB free tier. The worker image shares its
  `python:3.11-slim` base with the broker. Check the registry's size after the first push.
- On CPU, the worst case for one execution is about an hour of 1 vCPU, a few cents. On an L4 it would be about $1.
  Cancelling an execution from the kill switch would save at most that, at the cost of a new IAM permission and more
  code in the switch. Revisit it if parallelism goes above 1, or if a job image ever runs something other than
  `fleet-worker`.
- GPU capacity on a new account depends on a provider's approval, not on our configuration. The PC and Colab
  workers stay first-class, so the fleet never waits on one provider.
- Like `broker_image`, `job_image` lives in the shell. A plan without it plans the job's removal, which is harmless
  (the job is stateless), but the plan must be read for it.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| CPU first, a GPU quota of 1 | Asking for 3 GPUs; Compute Engine GPU VMs | GPU capacity depends on a provider's approval, not our configuration | L4 quota exists (see the phase 6b notes) |
| No cancel in the kill switch; the worker's 403 exit stops it | A cancel of executions from the switch | A runaway execution costs up to about an hour of 1 vCPU (a few cents) on CPU, about $1 on an L4 | Parallelism goes above 1, or a job image runs something other than `fleet-worker` |
| Started by hand | Starting jobs from the backlog (Scheduler or Eventarc) | No autoscaling | Phase 7 (done: 0034) |

## Alternatives considered
- **Compute Engine GPU VMs:** the quota is also 0 for new accounts and harder to get, and a VM does not exit by
  itself.
- **A cancel in the kill switch (Q110 as first accepted):** dropped for the reasons above.
- **Asking for 3 GPUs:** a larger request is less likely to be approved. A quota of 1 is also a hard guard: Google
  refuses a second execution started by mistake.
- **Starting jobs from the backlog (Scheduler or Eventarc):** autoscaling belongs to phase 7.

## Outcome (2026-11-29)
Applied in two reviewed plans. The first execution did 20 of 20 `echo` jobs. It took 54 s to start, exited after
2 minutes idle (`exit(0)`), ran 3.4 minutes in all, and cost under a cent.
