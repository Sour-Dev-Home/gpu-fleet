# 0031. `fleet-enqueue --upload-inputs`: inputs reach S3 before their jobs exist

**Status:** Accepted (maintainer, 2026-11-29)
**Date:** 2026-11-29
**Builds on:** [0002](0002-pull-based-broker.md), [0029](0029-named-worker-tokens.md),
[0030](0030-colab-notebook-workers.md).

## Context
In S3 mode a worker downloads a job's input through a presigned URL for `inputs/<data class>/<sha256>`. The first real
Colab run (2026-11-29) failed every job with "input not available (HTTP 404)": `fleet-enqueue --demo` only registered
jobs, and nothing put the demo bytes in the bucket. A job whose input is missing can only fail, and it burns a lease
and a retry doing so.

## Decision
`fleet-enqueue` gets `--upload-inputs BUCKET` (or `FLEET_INPUTS_BUCKET`):
1. **Upload before register.** Every demo input is put at `inputs/<data class>/<sha256 of its bytes>` first; only then
   are the jobs POSTed. The key is built by the same function the broker uses (`s3.input_key`), and a test checks that
   the stored bytes hash to the registered `input_sha256`.
2. **Fail closed.** Any error other than "not found" on the existence check, and any failed upload, stops the run with
   exit status 1 and no job registered. The message names the step and the S3 error code (for example
   `HEAD input 0: 403 AccessDenied`), never the exception text, which could carry credentials. A 403 is not "missing":
   it says nothing about whether the object exists.
3. **HEAD, then skip.** An object that already exists is not uploaded again (content-addressed, so it is identical by
   construction); re-running a demo costs only HEAD requests.
4. **The caller's own credentials.** The upload uses the maintainer's AWS credentials through the default boto3 chain,
   not the broker's role and not a worker token. The maintainer is an exempt principal of the bucket's data-plane lock
   (ADR 0028); workers still never write inputs. `boto3` is imported only on this path, so the HTTP path stays standard
   library only.

## Consequences
- A demo in S3 mode is one command; a typo in the bucket or a missing permission fails before any job exists.
- The command now needs AWS credentials and `boto3` when the flag is used (the broker image already has it).
- Inputs are never deleted by this tool; the bucket's lifecycle rules own that.
- Real footage inputs are not covered: they come from the capture pipeline, with their own upload path (later phase).

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| The CLI uploads inputs before it registers jobs, with the caller's own credentials | The broker uploads on `POST /jobs` (bulk bytes through the broker, write access to `inputs/`); register first, upload after; a separate upload script | The command needs AWS credentials and `boto3` when the flag is used | [NEEDS VERIFICATION] |
| `botocore[crt]` in the broker's `dev` group (amendment) | A main dependency (adds the CRT to the broker image); exporting the session as environment variables | The PC path needs the dev group; the image gains nothing | [NEEDS VERIFICATION] |

## Alternatives considered
- Have the broker upload inputs on `POST /jobs`: rejected, it would carry bulk bytes through the broker and give it
  write access to `inputs/`.
- Register first, upload after: rejected, workers can lease a job whose input is not there yet.
- A separate upload script: rejected, the hash used for the key and for the job must come from the same code.

## Amendment (2026-11-29, Accepted by the maintainer): the login credential provider
The revocation drill ran `--upload-inputs` with `aws login` credentials for the first time (the first Colab run's
inputs were uploaded by hand, and the tests use a fake S3 client). `boto3.client("s3")` raised
`MissingDependencyException`: botocore reads `aws login` sessions only with its CRT extra. `botocore[crt]` is now in
the broker's `dev` dependency group, which `uv run` on the PC installs and the image (`--no-dev`) does not, so
Cloud Run gains nothing. A test fails if `awscrt` is missing; a real `aws login` session resolved with
`method: login` after the change. Rejected: a main dependency (adds the CRT to the broker image for a PC-only
path), and exporting the session as environment variables (works, `aws configure export-credentials`, but puts
keys in a process environment for every run).
