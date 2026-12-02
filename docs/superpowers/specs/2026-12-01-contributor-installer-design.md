# Contributor installer: design

**Date:** 2026-12-01. **Status:** approved in conversation section by section; this written spec awaits review.
**Phase:** 10, contributor mode (docs/phases.md). **ADR:** 0044 (to be written with the implementation).

## Goal
Anyone the maintainer hands an invite to can lend a normal Windows PC's GPU to the fleet, and stop or uninstall at
any time. The contributors are a **small trusted circle** (people the maintainer can reach and revoke); they run
**`open` jobs only** (Q150: a volunteer's machine gets no footage and no derived text).

Prior art checked (2026-12-01): AI Horde (volunteer GPUs for image/text, single-image captioning only), BOINC (no
established AI workloads), Petals (shards one huge model; not our problem). None turns open video into shot-level
descriptions, so this stays a narrow contributor path for the fleet's own pass 1, not a general platform.

## Decisions (each approved in conversation)
| Topic | Choice | Rejected |
|---|---|---|
| Audience | Small trusted circle, `open` only | Public BOINC-style; footage to friends (contradicts Q150) |
| Run mode | Start menu shortcut opens a console; stop from that window | Tray app; run-when-idle |
| Ollama | Private pinned copy in the install folder, own port | Use theirs; require it beforehand |
| Credentials | Invite file, imported once, then deleted | Paste a token; pre-minted slots |
| Packaging | PowerShell installer in a release zip (approach A) | Unsigned `.exe` (SmartScreen; signing costs money); instructions only |

## 1. What gets installed, and where
Everything under `%LOCALAPPDATA%\FleetWorker\`, per user, no admin rights.

| Part | Source | Size | Verified by |
|---|---|---|---|
| `uv` | astral-sh release, pinned version | ~40 MB | SHA-256 pinned in `install.ps1` |
| Python 3.12 + venv | `uv python install`, `uv venv` | ~100 MB | uv |
| Worker + dependencies | release wheel + `requirements-windows.txt` at the same tag | ~150 MB (PyAV bundles FFmpeg) | `--require-hashes`; wheel `WHEEL_SHA256` |
| Ollama | `ollama-windows-amd64.zip` (CUDA included); AMD adds `ollama-windows-amd64-rocm.zip` | 1.6-1.9 GB | the release asset's SHA-256, pinned |
| Model | `qwen3-vl:8b-instruct`, pulled on first start into `FleetWorker\models` | ~6 GB | the worker's digest check against `models.lock` |

- **Before any download:** the GPU is read from WMI (`Win32_VideoController`): NVIDIA or AMD with at least 8 GB of
  VRAM, and 12 GB of free disk; otherwise a plain message and nothing downloaded.
- **One installer per release:** the uv, Ollama and wheel hashes are written into `install.ps1` when a
  `worker-v*` release is cut, so the installer from a tag installs exactly that version. Updating = running a newer
  installer over the old install; the model and token are kept.
- About 8 GB is downloaded on the first run; the invite message says so.

## 2. Invite file and token storage
- **Invite:** `<name>.fleetinvite`, JSON `{"v": 1, "broker_url": "...", "name": "<name>", "token": "<43 chars>"}`.
- **Making one:** `scripts/new-invite.ps1 -Name <name>` calls `new-worker-token.ps1 -Clearance open` (token in the
  vault as `FLEET_WORKER_TOKEN_<NAME>`, prints only the registry entry), sets `"max_leases": 1` on the entry, writes
  the invite to a path the maintainer chooses, and reminds them to delete it after sending it privately. The entry
  goes live with the usual registry roll (several invites per roll).
- **Import (install.ps1):** strict checks: `v` is 1; `broker_url` equals the URL built into the installer exactly (a
  forged invite cannot point a GPU elsewhere); `name` matches `^[a-z0-9-]{1,32}$`; `token` is 43 URL-safe
  characters. Any failure: a plain message, nothing stored. On success the token is stored with DPAPI for that
  Windows user (`ConvertFrom-SecureString`) in `FleetWorker\token.dpapi`, and the invite file is deleted.
- **At start:** decrypted into the worker process's environment only; never a file or a command line.
- **Revoke:** remove the registry entry and roll; the start script turns a 401 into "This invite is no longer valid;
  ask for a new one". No token-check endpoint (a bad token shows on first start).
- **A forwarded invite** exposes one `open`-only token, capped at one lease, visible by name in `leased_by`/`done_by`.

## 3. Start, stop, uninstall
Shortcuts: **"Fleet: contribute GPU"** and **"Fleet: uninstall"**.

`start.ps1`, in a console window:
1. Refuses a second running copy.
2. If an Ollama on `:11434` has a model loaded (`/api/ps`), refuses ("stop it first"); an idle one is fine.
3. Starts the private Ollama: `FleetWorker\ollama\ollama.exe serve`, `OLLAMA_HOST=127.0.0.1:11535`,
   `OLLAMA_MODELS=FleetWorker\models`. Loopback only.
4. First run: pulls the model with progress.
5. Runs the worker: runner `pass1`, `--idle-exit 20m`, `--max-consecutive-failures 3`.
6. Shows one human line per job (`✓ shot done in 9.8 s (12 today)`); the JSON log goes to `FleetWorker\logs\`.
7. On exit, stops the private Ollama (frees the GPU memory).

| Action | Result |
|---|---|
| Ctrl+C once | Finishes the shot in hand, takes no new one, exits |
| Ctrl+C twice, or closing the window | Stops now; the unfinished job returns when its lease expires |
| 20 min without work | Exits by itself |
| 3 failures in a row | Stops with "something's wrong on this PC or the fleet" |

`uninstall.ps1`: confirms, stops anything running, deletes `FleetWorker\` (Ollama, models, venv, logs, token) and
both shortcuts, and reminds the contributor to tell the maintainer (the registry entry stays live until revoked).

## 4. Fleet changes
**Broker** (deploy and a registry roll):
1. **Per-token lease cap:** an optional `max_leases` on a registry entry; at the cap `/lease` answers "no job".
   Contributor entries get 1; the maintainer's own workers have none.
2. **A rate-limit bucket per token** instead of one shared by all worker tokens (closes the "accepted until phase 10"
   item in docs/security.md).

**Worker** (release 0.0.6):

3. **Circuit breaker:** `--max-consecutive-failures N` in the exit policy; off by default. On 2026-12-01 a broken
   setup cost 3 attempts on each of 89 jobs; with N = 3 each worker would have stopped after 3.
4. **Windows stop signals:** a second SIGINT exits at once; SIGBREAK (console window closed) is handled like it.

**Work to contribute:** an `open` batch, starting with the Sintel shots (CC-BY), which is also the end-to-end test.

## 5. Testing
| Layer | How |
|---|---|
| Broker and worker changes | pytest; every behaviour change has a test that fails without it; `scripts/mutate.py` on the cap, the bucket and the breaker |
| Installer logic | Small PowerShell functions (invite checks, GPU and disk checks, hash verification), run from pytest via `pwsh` (on CI's Ubuntu runners); text checks that every download is hash-pinned and the broker URL is pinned |
| Clean machine | Windows Sandbox: a test switch passes the hardware check and runs one open demo job on CPU with a tiny model: install, invite, start, job, Ctrl+C, uninstall, on a Windows that never had Python or Ollama |
| Real GPU | The maintainer installs as a test contributor against the open Sintel batch; then one friend |

## 6. When quarantine and second-worker agreement come
Deferred for the trusted circle, with explicit triggers (ADR 0044; docs/security.md's quarantine item points here).
Any one of these starts the quarantine work first:
1. A contributor the maintainer cannot personally reach (a friend of a friend, a public invite).
2. Open results published without the maintainer reading them (e.g. shown automatically on a site or shipped).
3. More than about 5 contributors, or any running unattended for days.
4. Any class beyond `open` going to contributors (ruled out by Q150).

The first step is quarantine with a spot-check: contributor results land under `results/open-quarantine/` and a
command promotes or rejects them. Second-worker agreement comes later, if ever: the same model at temperature 0
gives different text on different GPUs, so agreement needs a similarity or judge check (its own small research
problem) and doubles the GPU cost of every job.

## Out of scope
Result quarantine and agreement (section 6), an `.exe` and code signing, a tray app, auto-update, a token-check
endpoint, run-when-idle, footage or derived jobs for contributors.
