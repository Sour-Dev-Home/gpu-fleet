# 0121. Agent profile edits apply from the next job, without a restart

**Status:** Accepted (maintainer, 2026-12-19)
**Date:** 2026-12-19
**Amends:** [0117](0117-claude-agent-briefs-run-as-fleet-jobs.md) (the profile file is read once at start)

## Context
The laptop worker read `FLEET_AGENT_PROFILES` once at start. Every edit (a new preflight command, a time limit)
needed a restart, and a restart costs the maintainer the vault password, because the worker token comes from a
locked SecretStore. Profile edits are frequent while a project's setup is being found; a restart is rare and costly.

## Decision
1. A `ProfileSource` (path, last good profiles, last seen `(mtime_ns, size)`, fingerprint) is given to the agent
   runner. Each job calls `current()` once, as its first step, and uses that snapshot to the end.
2. `current()` stats the file. Unchanged: return the last good set, no parse. Changed: parse it again.
3. A bad edit (unreadable, invalid, no profile) or a missing file keeps the last good set and logs one warning, with
   the error text, per changed version (the last seen stat is updated, so polls do not repeat it). A later good edit
   loads. Startup is unchanged: a bad file at start still stops the worker.
4. Each successful load logs the first 12 hex characters of the file's SHA-256 and the profile names.
5. The point is the start of a job, not the lease attempt: the lease request advertises `holds` and
   `prompt_versions`, which the broker client fixes at start. A reload at lease time could not change them either,
   and per job is the only point where "a running job keeps its snapshot" holds by construction. So a change to a
   profile's `hold` or a build's holds still needs a restart (the runbook says so).

## Consequences
- Profile edits cost no restart and no password; the log line says which version a job used.
- The hand-back could carry the fingerprint (for example `profiles_version` next to `session`); not done, the
  schema is unchanged. Meanwhile each job logs its version, and warns when it runs a stale one (the file changed
  but cannot be used).
- The file is read once per change and parsed and hashed from those same bytes; a stat before and after the read
  guards against a write during it (the next job reads again). Any parse error, even an unexpected one, keeps the
  last good set.
- A leased job naming a profile advertised at start but gone now fails retryable, not permanently.
- The token registry could use the same pattern later (stat, keep last good, warn once).

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Stat the file at each job start; re-parse only on change; keep last good on error | A file-watcher thread; a SIGHUP-style reload command; reloading the token too | A watcher or signal would apply an edit between jobs and could reject it early, at the price of a thread, a platform-specific signal (Windows has none) and races with a running job. We give up live changes to the set of profiles (add, remove, rename: the broker routes by the holds advertised at start, so a new profile gets no jobs and a removed one is leased and fails retryable), to a profile's `worktrees` (follow-ups of earlier jobs need the old path), to a build's holds, and token rotation, all without a restart (the reload warns about the first three), and an edit made between a job's lease and its start is seen by that job | Holds change often, or the token can be read without a password prompt, or a second reloadable file appears |

## Alternatives considered
- **Watcher thread:** more moving parts, a race with a job that has begun, and nothing to gain: a worker only needs
  the profiles when a job starts.
- **Reload command or signal:** an extra step the maintainer must remember; the point was fewer.
- **Reloading the token:** it is the reason for the restart, but the secret lives in a locked store; reading it
  again would ask for the password anyway.
