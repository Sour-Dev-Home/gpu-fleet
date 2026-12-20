# 0128. A local relay submits agent jobs for Claude sessions

**Status:** Accepted (maintainer, 2026-12-20)
**Date:** 2026-12-20
**Amends:** [0117](0117-claude-agent-briefs-run-as-fleet-jobs.md) (who runs `fleet-agent submit`)
Implementation notes (2026-12-20): steps 3-4 and Consequences describe the protocol as built after review.

## Context
`fleet-agent submit` and `follow-up` need the broker's admin token, which lives in the password-locked `fleet` vault
(docs/secrets.md). A Claude session must never hold that password or the token, so today the Metaphor session
writes a brief and the maintainer pastes a long `with-secrets.ps1 ... fleet-agent submit ...` command for every job.
The maintainer finds this too much friction, and pasting without reading the brief is not a real review step either.
The admin token can also cancel jobs and do every other admin call, so handing it to sessions is not an option.

## Decision
1. A new subcommand, `fleet-agent relay`, which the maintainer starts once per sitting through
   `./scripts/with-secrets.ps1 -Names FLEET_BROKER_URL,FLEET_ADMIN_TOKEN -- uv run --project broker fleet-agent relay
   --profile metaphor`. The token stays in that process's memory; nothing new is stored anywhere.
2. Sessions ask by writing a file to the queue folder (`FLEET_AGENT_QUEUE`, default `%LOCALAPPDATA%\fleet\agent\queue`,
   never in a repo). They write `<name>.tmp`, then rename it to `<name>.json`, so the relay never reads half a file.
   Two kinds:
   - `{"kind": "submit", "brief": "<text>", "base": "<40 hex>", "profile": "metaphor"}`, plus the optional
     `requires`, `serial_group` and `model` that `submit` takes;
   - `{"kind": "follow_up", "job_id": "agent-...", "message": "<text>"}`, only for a job this relay posted in this run (not one recovered from an earlier run).
3. The relay applies the same checks as `submit` (40-hex base, brief at most 1 MiB of non-empty UTF-8, `requires`
   names, model), plus its own limits:
   - the profile must be one given with `--profile` at start (repeatable);
   - at most `--max-jobs` (default 10) post attempts per start, submits and follow-ups together, counted before the
     post, so an unanswered post counts;
   - it stops by itself after `--hours` (default 12), so the token never outlives the sitting.
4. For each request it first claims the file by renaming it to `queue/work/<uuid>--<name>.json` and serves only that
   file, once. Before the post it records the job id in `work/<uuid>--<name>.state.json`. It then writes
   `queue/done/<name>.result.json` with the job id or the reason it refused, plus `in_reply_to` (the sha256 of the
   request's bytes, so a session can confirm a result is for its own request), then moves the claim to
   `queue/done/`. A refusal never posts anything.
   - Names are 1-100 of `A-Z a-z 0-9 . _ -`, not ending in `.result` or `.state`. A bad name gets `rejected-<8 hex>`, a reused
     name `<name>-dup-<8 hex>`; an existing result is never overwritten.
   - If the post raises or gets no answer, the result carries the job id and an `unconfirmed` error; the job may
     exist, and it is status-polled like any other.
   - If the relay dies or filing fails, the claim stays. At the next start each leftover claim is filed as
     `{"error": "interrupted: ...", "job_id": <if known>}` and is never re-posted. A recovered job id is
     status-polled only (at most `--max-jobs` of them) and is never a follow-up target: follow-ups are accepted
     only for jobs this relay posted in this run, because a same-user process can plant a sidecar. A sidecar with
     no claim is deleted; request names ending in `.result` or `.state` are refused.
   - Result and status files are written to a random, exclusively created temp name and renamed over the target; a
     link at the target is refused.
5. Hand-backs still arrive in the inbox (`inbox/<job_id>.json`, ADR 0117), which a session reads without any token.
   For a job that fails without a hand-back, the relay polls the state of its own jobs every 60 s and writes
   `queue/status/<job_id>.json` (`state`, `updated`).
6. The relay prints one line per request: the file name, the job id or the refusal. It never prints or logs the
   brief, which is `derived` text.

## Consequences
- The maintainer types one command per sitting instead of one per job, and Ctrl+C stops it.
- Any process running as the maintainer can write to the queue while the relay runs. What it can do is bounded:
  agent jobs for the allowed profiles only, `derived` class and tailnet transport only, at most `--max-jobs`, run
  under the worker's guards (ADR 0117) and ending as a PR. It cannot cancel jobs, change the registry or make any
  other admin call.
- The relay exits 2 if `queue`, `queue/done`, `queue/status` or `queue/work` is a symlink or junction (checked at
  start and before every claim, filing and status write); request files that are links are skipped.
- Accepted residual race: a same-user loop that swaps a folder for a junction between the check and the write can
  still win a tiny window. A same-user process can already write those files directly, and the relay only has to be
  no easier a path than that. Held directory handles were considered and not built.
- A queued job's PR goes through the mod's own review rules; this relay adds no new merge path.
- `fleet-agent wait` and `list` (online) still need the token; sessions use the inbox, `queue/status/` and
  `list --offline` instead.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A relay the maintainer starts, holding the admin token in memory | A narrow submit-only token readable by sessions | Jobs are submitted only while the relay runs | Jobs should be submitted while the maintainer is away (then a scoped token and an ADR) |
| A file queue in LOCALAPPDATA | A localhost HTTP port | A request is a file rename, not an API call; no live answer | More than one machine's sessions need to submit |
| Per-start job cap and lifetime | No limits (the maintainer reviews PRs) | A long session may hit the cap and need a restart | The cap is hit in normal use |
| Profile allowlist given at start | Any profile | A new profile needs a restart with another `--profile` | Never: the allowlist is the boundary |

## Alternatives considered
- **A submit-only broker token in Windows Credential Manager:** no step for the maintainer at all, but a broker auth
  change, a new secret in Terraform, and a credential any process running as the maintainer can read at any time.
- **The admin token in Credential Manager:** every session would get every admin power. Rejected.
- **Unlocking the vault with a password timeout:** SecretStore unlock is per PowerShell process, so it doesn't reach a
  session's shell.
