# 0127. A tailnet job must name a profile

**Status:** Accepted (maintainer, 2026-12-20)
**Date:** 2026-12-20
**Amends:** [0117](0117-claude-agent-briefs-run-as-fleet-jobs.md) (what `POST /jobs` accepts for a tailnet job)

## Context
A tailnet job is an agent with a repo checkout and a shell (0117). The lease query only matches a job whose `requires`
is a subset of the worker's `holds` (`store.py`, `AVAILABLE_SQL`), so a job with no `requires` matches every worker
that has the capability and the model. A job submitted without a profile could be leased by a machine that was never
set up for it. `fleet-agent submit` and `follow-up` always send `profile:<name>`, so only a hand-written request can
omit it.

## Decision
1. `NewJob` rejects (422) a job with a repeated name in `requires`, for any transport: it is a typo.
2. `NewJob` rejects (422) a `transport: "tailnet"` job whose `requires` has no item starting with `profile:`. A bare
   tool name such as `ghidra` is not enough: the routing intent is that the job waits for a worker with that profile.
   Other items (`ghidra`) may follow the profile item. The item must fully match `profile:[a-z0-9][a-z0-9-]{0,39}`,
   the worker's own profile-name shape (`profile.py`), so `profile:` or `profile:Metaphor` is refused: no worker
   could ever lease it. The broker checks the name's shape only, not that the profile exists, because the broker has
   no list of profiles.
3. Rows already in the database are not re-validated; the check runs at submission only.

**This is a routing guard, not a security boundary.** `holds` is declared by the worker itself in `LeaseIn`, so a
worker can claim any profile. The real boundaries are the data-class clearance (set by the broker's registry, not the
worker), `pinned_to` (a registry token name), and `POST /jobs` being admin-only (anyone who can submit is already
trusted to run agents).

## Consequences
- A forgotten profile fails fast at submission with a 422, not later as a job that the wrong machine leases.
- Existing queued tailnet rows without a profile stay leasable by any matching worker; none are expected, and
  `fleet-agent list` shows them.
- Optional, not built: a lease-side defence, so even a bad row cannot match, by adding to `AVAILABLE_SQL`
  (`store.py:146`) `AND (transport IS DISTINCT FROM 'tailnet' OR cardinality(requires) > 0)`. It would also cover rows
  written by other means than the API.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Require a `profile:` item at submission (API validation) | Any non-empty `requires` | A tailnet job cannot be routed by tool name alone; the `profile:` prefix is a naming convention the broker now knows | A second routing scheme needs tailnet jobs without profiles |
| Validate at submission only | Also guard the lease SQL | Rows written some other way, or before this change, are not covered | A job is found leased by the wrong machine, or anything writes to `jobs` outside the API |
| Call it a routing guard | Present it as access control | No protection against a worker that lies in `holds` | Workers run for people other than the maintainer (then `holds` must come from the registry) |

## Alternatives considered
- Derive `requires` from a separate `profile` field: a larger API change for the same effect, and `fleet-agent` already
  sends the item.
