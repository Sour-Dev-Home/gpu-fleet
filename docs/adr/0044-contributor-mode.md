# 0044. Contributor mode: invites, a Windows installer, per-token limits

**Status:** Accepted (maintainer, 2026-12-02; decision Q168)
**Date:** 2026-12-01
**Spec:** [docs/superpowers/specs/2026-12-01-contributor-installer-design.md](../superpowers/specs/2026-12-01-contributor-installer-design.md)

## Context
Phase 10 lets people outside the maintainer's machines lend a GPU. Q150 keeps footage and derived text on the
maintainer's backends, so contributors run `open` jobs only. The circle is small and trusted: people the maintainer
can reach and revoke. docs/security.md listed what must exist first: per-worker identity (ADR 0029), lease caps,
and buckets per token. On 2026-12-01 one broken setup cost 3 attempts on each of 89 jobs before anyone noticed.

## Decision
- **Invite.** `scripts/new-invite.ps1` makes an `open`-only token and writes `<name>.fleetinvite` (`{"v": 1,
  "broker_url", "name", "token"}`). The registry entry gets `"max_leases": 1`. The installer accepts an invite only
  if its `broker_url` equals the URL built into the installer. It stores the token with DPAPI for that Windows user
  and deletes the invite.
- **Broker.** A registry entry may carry `max_leases`. The claim counts the token's unexpired leases in SQL, under
  a per-token advisory lock, so two concurrent claims cannot both pass. At the cap `/lease` answers 204, as for an
  empty queue. Every token gets its own rate bucket in each route group.
- **Worker 0.0.6.** `--max-consecutive-failures N` counts leased jobs that did not finish; a finished job resets
  it, and when it trips the worker exits 3. A second Ctrl+C, or SIGBREAK (a closed console), exits at once with 130.
  A 401 exits 4. A `job leased` log line lets a console time each job.
- **Installer.** A zip of Windows PowerShell 5.1 scripts (5.1 is on every Windows 10 and 11) installs under
  `%LOCALAPPDATA%\FleetWorker`, per user, with no admin rights. It installs uv, Python 3.12, the worker, and a
  private Ollama v0.40.19 on `127.0.0.1:11535`. Every download is pinned by SHA-256 in `pins.json`. The GPU check
  reads the display driver's 64-bit memory size from the registry, because WMI's `AdapterRAM` is 32 bits and reads
  4 GB at most.
- **Release step.** The maintainer runs `scripts/build-installer.ps1` after each `worker-v*` release. It verifies
  the wheel's attestation and writes the version, the broker URL, the bucket host and the wheel's hash into
  `pins.json`. `release-worker.yml` does not build the zip: a public asset would publish the broker URL, and the
  wheel's hash exists only after that workflow runs.
- **Quarantine and second-worker agreement: deferred.** Any one of the spec's section 6 triggers starts that work
  first: a contributor the maintainer cannot reach, open results published unread, more than about 5 contributors
  or any unattended for days, or a class beyond `open` going to contributors.

### The maintainer's decisions (2026-12-01)
1. **Breaker scope.** A job counts as failed only when the worker gives up on a job it holds: the runner raised, or
   the input could not be fetched (the 2026-12-01 403 case). A runner's invalid output counts too: it is this PC's
   fault. A lost lease and a broker outage after the lease count as "ran": not this PC's fault, and the backoff
   handles outages.
2. **GPU offload: warn, never refuse.** When the model does not fully fit in the GPU's memory, `start.ps1` says
   shots will be slower and carries on.
3. **Exit status 4 and the `job leased` line:** kept.
4. **Release step:** a script the maintainer runs; `release-worker.yml` stays unchanged.
5. **Requirements:** the installer bundles `notebooks/requirements-colab.txt` as its `requirements.txt`.
6. **Leftover private Ollama.** Before it starts its own Ollama, `start.ps1` stops a process listening on
   `127.0.0.1:11535` only if its executable is `FleetWorker\ollama\ollama.exe`. It never stops another process: if
   anything else still listens there, it refuses to start and says so.
7. The plan's open questions 7-10 stand as written: a second Ctrl+C waits for the model call; "today" counts from
   today's log; test mode runs `qwen3:0.6b` with the smoke runner; Task 2's tests settle the SQL assumption.

## Consequences
- **Deploy order.** Deploy the new broker before any registry with `max_leases`: an older broker refuses unknown
  keys and would not start. Before rolling back to an older broker image, remove `max_leases` from the registry
  first.
- The per-instance request ceiling rises from 20/s to (worker tokens x 20/s). Cloud Run's max-instances cap still
  bounds the bill, and a leaked token still gets 20/s.
- A contributor whose PC crashed waits up to one TTL (60 s) for its next job: its old lease counts until it
  expires.
- Closing the window can leave the private Ollama idle until the next start or uninstall. It runs in its own
  hidden console so that Ctrl+C cannot stop it mid-shot. Its model unloads after 10 minutes idle.
- Decision 6 matches path and port only. Ollama's runner processes are the same `ollama.exe` on other ports, so a
  leftover runner is not stopped at the next start, and that session may load the model partly on the CPU (slower
  shots, a warning only). That session's own end (Ctrl+C or idle, not a closed window) frees it:
  `Stop-PrivateOllama` stops every process running from `FleetWorker\ollama`, runners included. Widening the start-time rule to the leftover's child processes is the maintainer's call.
- On Windows, a second Ctrl+C takes effect when the model request in flight returns (Python delivers signals to
  the main thread between instructions).
- A SIGTERM followed by a Ctrl+C also exits at once with 130: the second stop request wins, whatever the first was.
- A failed job whose `/fail` call is refused (the lease was lost) or runs out of retries is recorded as "ran", like
  any lost lease, so it resets the breaker's streak. The broker's attempt limit still bounds the damage.
- One manual, tested command per release. The zip goes out privately with the invite.
- A forwarded invite exposes one `open`-only token, capped at one lease, visible by name in `leased_by`/`done_by`.

**Still to check in Windows Sandbox** (the tests cannot reach these):
- A hidden `Start-Process` with redirected output gets its own console on 5.1 and on 7, so Ctrl+C does not reach
  Ollama.
- A second Ctrl+C while `start.ps1` runs its `finally` block still stops Ollama and releases the lock.
- `Remove-Item -Recurse` in the uninstaller does not follow a junction out of `FleetWorker`.
- Redirecting a native command's stderr with `$ErrorActionPreference = 'Stop'` does not abort the install on 5.1.
- After an install, `~\.local\bin` has no `python3.12.exe` and `HKCU:\Software\Python` has no entry from uv
  (`uv python install --no-bin --no-registry`): nothing of Fleet outside `FleetWorker` for uninstall to miss.

**Follow-up.** Add `--signer-workflow` (release-worker.yml) to `gh attestation verify`, in the runbook's Colab step
and in `scripts/build-installer.ps1`, so only a wheel built by that workflow passes.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A PowerShell installer with a private, pinned Ollama | A tray app; an unsigned `.exe` (SmartScreen; signing costs money); instructions only; the contributor's own Ollama | One manual, tested command per release; a leftover Ollama runner may load the model partly on the CPU until the session ends | Widening the start-time rule is the maintainer's call (stated in the ADR) |
| `max_leases` per token, counted in SQL under a per-token lock | Counting in Python (two broker instances race); a cap with no lock | The per-instance request ceiling rises from 20/s to worker tokens x 20/s; the broker must be deployed before a registry with `max_leases` | [NEEDS VERIFICATION] |
| Invite files that carry a token | Pasting a token; pre-minted slots | A forwarded invite exposes one `open`-only token capped at one lease | [NEEDS VERIFICATION] |

## Alternatives considered
- A tray app or run-when-idle (more code than a console window, for a small circle); an unsigned `.exe`
  (SmartScreen; signing costs money); instructions only (too many steps to get right).
- Using the contributor's own Ollama (version and model drift, a shared GPU), or requiring it beforehand.
- Pasting a token (it ends up in shells and chats), or pre-minted slots (tokens nobody owns).
- Counting leases in Python (two broker instances race); a cap with no lock (READ COMMITTED lets two concurrent
  claims through).
- Building the zip in `release-worker.yml` (it publishes the URL, and the wheel's hash is not known yet); a
  separate `requirements-windows.txt` (a byte-identical copy of the universal `requirements-colab.txt`).
