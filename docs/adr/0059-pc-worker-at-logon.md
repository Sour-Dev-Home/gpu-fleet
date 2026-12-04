# 0059. The PC worker starts at Windows logon

**Status:** Superseded by [0063](0063-pc-worker-on-demand.md) (2026-12-04). Was: Accepted (maintainer, 2026-12-04).
**Date:** 2026-12-03

## Context
The PC (RX 9070) is the fleet's fastest GPU and one of two backends cleared for footage. On 2026-12-03 a batch of 21
jobs ran 0 of 21 on it because nobody had started its worker; the PC worker was a hand-typed command. The maintainer
decided the "what" the same day: it starts by itself when they log on. The how below is Proposed.

## Decision
- `scripts/pc-worker.ps1` is the launcher: it reads the token from the local `fleet` vault (`FLEET_WORKER_TOKEN_PC`,
  docs/secrets.md), waits up to 3 minutes for the native Ollama on `127.0.0.1:11434`, then runs
  `fleet-worker` with `FLEET_RUNNER=pass1`. The environment comes from the pure function `Get-PcWorkerEnv`
  (`scripts/PcWorker.psm1`), which drops every inherited `FLEET_*` and `OTEL_*` name.
- **No idle exit**: neither `--idle-exit` nor `FLEET_IDLE_EXIT`. An empty poll backs off to one request a minute
  (`Backoff` cap 60 s), at most about 1,440 requests a day, a few bytes each. Ollama loads the model only when a job
  arrives, so an idle worker holds no graphics memory. `--max-consecutive-failures 3` stays.
- `scripts/pc-worker-autostart.ps1 -Install | -Uninstall | -Status` registers a per-user Scheduled Task: trigger
  "at logon of this user" (30 s delay), `InteractiveToken` (runs only while logged on, no stored password),
  `LeastPrivilege` (no admin), no time limit, never two copies. It runs `pwsh -WindowStyle Minimized -File
  scripts/pc-worker.ps1`: a visible console, minimized. Closing the window stops the worker.
- **The vault password is never stored.** If the vault is locked at logon, its own prompt appears in the minimized
  window, and the maintainer types it once per logon. Windows does not flash a minimized console for this, so the
  launcher restores its own window (`ShowWindow` SW_RESTORE) and brings it forward before any prompt; `-Status` says
  "task running but the worker has not started: check its console" when the task runs with no worker process. A named
  mutex (`Local\FleetPcWorker`) keeps a second launch from prompting or starting. If the vault needs no password, it
  just starts. `ConvertFrom-SecureString`, an unlock script or a password in the task are rejected by a test.

## Consequences
- A batch finds the PC worker already polling after every logon. A closed window, a sleep, or a logoff stops it; so does
  a reboot until the next logon (it does not run before anyone logs in).
- The task definition and the worker's environment are tested without registering anything.
- The worker runs from the repo checkout (`uv run --directory worker`), so a checkout on a branch with a worker change
  is the worker that runs. The released wheel (the installer's way) is not used here.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Task at logon, interactive token, minimized window | A Windows service or a task "whether the user is logged on or not" | Nothing runs before logon or after logoff; in exchange no stored password, no admin, and the worker sees the user's vault and Ollama | The PC becomes an unattended server (then a service with a dedicated token store) |
| Vault password typed in the window once per logon | Storing it (DPAPI file, credential in the task), or an unlocked vault | One typed password per logon when the vault is locked; the worker does not start until it is typed | The vault moves to a store the user's session unlocks (for example Windows Credential Manager) |
| No idle exit, cheap polling | The installer's 20-minute idle exit | About 1,440 tiny requests a day; a window that stays open | The broker bills per request, or the PC is needed for games (close the window or `-Uninstall`) |
| Minimized, not hidden | A hidden task | A taskbar button; the vault prompt is one click away | Never needed if the vault has no password |
| Run from the repo checkout with `uv run` | The released wheel in its own venv | A checkout change changes the worker; `uv` must be on PATH at logon | The PC worker is used while developing the worker (then pin a wheel) |

## Alternatives considered
The contributor installer's `start.ps1` (private Ollama on port 11535, DPAPI token file, 20-minute idle exit) is built
for volunteers' machines; the maintainer's PC already runs a native Ollama for other work, so it is not reused.
