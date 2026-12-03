# 0043. The cloud broker's AWS role signs footage links

**Status:** Accepted (maintainer, 2026-12-01; decision Q167)
**Date:** 2026-12-01
**Supersedes:** in part, Q82 in [0025](0025-presigned-urls-and-aws-federation.md): the `footage` half of "the cloud
broker's AWS role may Get only `inputs/open/*` and `results/open/*` and Put only `results/open/*`".

## Context
ADR 0025 kept the `fleet-broker` AWS role to `open` keys, so that a bug or a stolen broker identity could not reach
footage or derived text, and left footage to a later "own-backend role". ADR 0039 then sent pass 1 footage jobs
through this same broker: footage clips are uploaded to `inputs/footage/` (deleted after 14 days, Q149), the
broker's clearance includes `footage`, and only the `pc` and `colab2` tokens are cleared for it (Q150, Q157). The
role was never widened, so in the first trial (batch `ch1-s001-pass1`, 89 jobs, 2026-12-01) every lease came back
with a presigned link S3 refused: `input not available (HTTP 403)` on both workers. A presigned URL only works if
its signer may do the operation, and this signer may not read `inputs/footage/`.

## Decision
- The role may also Get `inputs/footage/*` and `results/footage/*` and Put `results/footage/*`. `derived` stays out,
  and so does any delete, ACL or other prefix. No Put on any `inputs/` prefix: footage inputs are uploaded by the
  maintainer's own AWS login (`fleet-enqueue --upload-inputs`), never through the broker.
- Who receives footage is still decided where it was: the broker's own clearance, the token registry (only `pc`
  and `colab2` are cleared for `footage`), and links signed per lease for the lease holder's keys only.
- Text tests pin the exact resource set (`scripts/tests/test_aws_broker_role.py`).

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| The one broker role also signs `footage` links (not `derived`) | A separate footage-only AWS role (a second federation, broker code to pick the signer per class, a deploy; the trial would wait a day or more) | Blast radius: a stolen broker identity could read footage clips younger than 14 days and pass 1 results (the maintainer's own copies) | [NEEDS VERIFICATION] |

## Consequences
- A stolen broker identity (Google service account plus federation) could read footage clips younger than
  14 days and pass 1 results. Those are the maintainer's own copies, on the maintainer's own backends. Note that
  pass 1 descriptions are stored under `results/footage/` (a result's key carries its job's class), so they are
  readable by this role; what stays out of reach is the `derived` prefix (pass 2 text, the script table, the
  story bible).
- The bucket policy's data lock (`DenyDataAccessExceptAllowedPrincipals`) already allows this role; no bucket change.
- Rejected: a separate footage-only AWS role (ADR 0025's own-backend role): it splits the blast radius, but needs a
  second federation, broker code to pick the signer per class, and a deploy; the trial would wait a day or more
  for little gain while the broker itself is the component that decides who leases footage.
