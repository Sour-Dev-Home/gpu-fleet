# 0094: Blender render jobs, a worker-downloaded Blender, and workers that take several job kinds

**Status:** Proposed
**Date:** 2026-12-07

**Builds on:** [0003](0003-content-addressed-results.md) (content-addressed results),
[0012](0012-context-hash-in-result-key.md) (context in the key), [0015](0015-data-class-clearance-capabilities.md)
(data class and capabilities), [0030](0030-colab-notebook-workers.md) (Colab Pro with units),
[0069](0069-runner-broker-signed-admin-transfers.md) (per-job-type step runner).
Design: [2026-12-07-blender-render-jobs-design.md](../superpowers/specs/2026-12-07-blender-render-jobs-design.md).

## Context

The maintainer makes Blender animations and wants them rendered across their own machines (homelab, Colab, laptop;
the PC later). They also want the fleet generalized beyond video description. Until now every worker process ran
exactly one kind of job, and nothing in the fleet runs a third-party binary.

## Decision

Approved in conversation by the maintainer on 2026-12-07; the ADR as written waits for their review.
1. **A new job kind, `blender-v1`.** Data class `open`. The packed .blend archive is the input, the frame range is
   the context, and a zip of the frames with a manifest is the result. The model field carries the Blender version,
   so the result key changes when the pin changes.
2. **The worker downloads Blender itself.** It uses a pinned 5.2 LTS build per platform, checks its sha256 and
   caches it. One install path serves Colab, the laptop, homelab, the PC and future volunteers.
3. **One worker, several kinds.** `FLEET_RUNNER` takes a list. The worker offers the union of its runners' kinds and
   sends each leased job to the matching runner. A runner that can't set up is dropped with a log line.
4. **No broker code change.** The result size cap rises to 512 MB by configuration.
5. **Scripts in a .blend never run on a worker** (`-Y`). Archive extraction refuses paths outside its folder.
6. **Volunteers are phase two.** No spot-check re-renders (maintainer: not worth it).

## Consequences

- Any machine with the `[render]` extra and a supported OS can render. Machines without it simply don't take
  `blender-v1` jobs.
- Chunks rendered on different GPUs can differ by sampling noise.
- Each machine downloads about 400 MB once; each Colab session downloads it again.
- Renders and pass 1 share machines with no priority between them.
- Colab render time spends the same unit balance as pass 1.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Worker downloads a pinned Blender | Per-backend installs (Ansible, notebook, by hand); a container image | A download per machine and per Colab session | Colab download time dominates short batches |
| One worker offers several kinds | One kind per process; priorities in the broker | No control over which kind a machine takes next | Renders crowd out pass 1 |
| Frame-range chunks, default 10 | Tiles or sample chunks for stills | Heavy stills don't parallelize | The maintainer renders heavy stills |
| `open` data, own machines first | A new "own machines only" class; volunteers now | Nothing private about the scenes | Volunteers join (phase two) |
| Accept noise differences across devices | One device class per batch | Barely visible noise seams between chunks | A seam is visible in a real render |
| No spot-check re-renders | Re-render a sample on a trusted machine | Trust in each worker's output | Volunteers join |

## Alternatives considered

- **A Blender worker image** (homelab and GKE only): rejected for the first version. Colab and the Windows laptop
  can't run it.
- **A priority field on jobs:** deferred. It is a broker schema change, and there is no crowding yet.
