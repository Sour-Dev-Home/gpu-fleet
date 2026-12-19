# Agent jobs: Claude Code briefs run on fleet workers (design)

**Status:** Accepted (ADR 0117, maintainer, 2026-12-19), designed with the maintainer on 2026-12-19
**First user:** the Metaphor accessibility mod's main session, which today runs about 20 worktree agents every 3 days
on the desktop

## Why

The desktop runs the game, the review app, the browser, the Metaphor session and its worktree agents at once. On
2026-12-18 Claude Code twice killed background jobs because free memory fell to about 4 GB of 31 GB, and one
pre-commit stage took about 4 minutes against a 10-second budget. Moving the agents to another session on the same
machine moves nothing. The fleet already leases work to other machines, so an agent's brief becomes a fleet **Job**,
and a second machine runs it.

Claude usage is not offloaded: every machine logged in to Claude Code draws on the same subscription windows. What moves
is the memory and CPU of builds, tests and checks.

## Facts this design rests on (Metaphor session, 2026-12-19)

| Fact | Value |
|---|---|
| Recent agents needing game data | 13 of 16 (base.cpk, 85.8 GB, read in place; extracted/, 21 MB) |
| Agent wall time | 16 to 80 min, median about 50 |
| End of every agent | `scripts/check.sh full`, then a PR through `scripts/dev/pr-auto.sh` (auto-merge, merge queue) |
| Agents querying Ghidra | about 2 or 3 of 16 |
| Ghidra contributions | through git only (hook-signatures.json, docs/findings); the project is rebuilt from the exe plus git |
| Desktop-only work | anything that runs the game, deploys, the Reloaded-II install, by-ear tests, saves |
| Conflict-prone files | tools/Metaphor.FieldGeometry, data/fields/guidance-report.json |
| Lesson | a pruned worktree made an agent impossible to resume after a merge conflict |

## Facts this rests on (gpu-fleet today, at 8f5de7b)

| Fact | Where |
|---|---|
| The broker signs URLs only for `open` and `footage` | `broker/src/fleet_broker/s3.py:36` |
| The cloud broker's AWS role can neither read nor write `derived` | `infra/aws/fleet/broker_role.tf:49-61` |
| `fleet-enqueue --via-broker` refuses `derived` | `broker/src/fleet_broker/enqueue.py:622` |
| A lease request carries only `capabilities` and `models`, and unknown fields are refused | `broker/src/fleet_broker/app.py:91`, `broker/src/fleet_broker/app.py:106` |
| A job is matched by data class against clearance, prompt version against capabilities, model against models | `broker/src/fleet_broker/store.py:122-128` |
| The per-token lease cap serialises claims with an advisory lock (the pattern serial groups follow) | `broker/src/fleet_broker/store.py:134-143` |
| Schema changes are add-only columns in `SCHEMA` and `MIGRATIONS` | `broker/src/fleet_broker/store.py:45-95` |
| Job-type names allow no hyphen (so the prompt version is `agent-v1`) | `broker/src/fleet_broker/jobtypes.py:20` |
| A worker's lease request is built from its runners' prompt versions and models | `worker/src/fleet_worker/http_broker.py:85` |
| Runners renew their lease at 2/3 of its TTL on a background thread | `worker/src/fleet_worker/protocol.py:60`, `worker/src/fleet_worker/loop.py:281` |

## Decisions

1. **Where.** The maintainer's laptop first (in the tailnet), one job at a time. It already has the game installed.
   More machines and more jobs at once come later, after a measured run.
2. **Through the broker.** A new job type, `agent-brief`, with the fleet's leases, heartbeats, dead letters and
   clearances. Not a Claude session messaging another, and not SSH from the Metaphor session.
3. **The job, and how its text moves.** Input: the **Brief** text, the repo, the base commit, the model, the
   **Requirements**, and an optional **Serial group**. Data class `derived`: a brief can quote game facts, and so can
   the hand-back. The cloud broker cannot move `derived` data (see Facts), and that stays so: the broker holds only
   the brief's and the hand-back's hashes. The brief and the hand-back move **directly over the tailnet**: the worker
   copies the brief from a folder on the submitting desktop over SSH (the laptop's key already reaches the desktop,
   keys-only, tailnet-only), checks its hash, and copies the hand-back back the same way. The desktop must be on to
   hand a job over; it is the submitter. Only workers cleared for `derived` receive these jobs. Game files, Ghidra
   projects and the maintainer's session logs never travel; a job names what it needs and a worker reports what it
   has.
4. **Requirements and matching.** A worker reports, with its lease request, the capability `agent-v1` (capabilities are prompt versions), its
   **Project profiles**, and its **Local builds** with their keys (for example `game:548ddc955c176867`, `ghidra`). The
   broker leases a job only to a worker that reports everything it requires. Desktop-only data (the session logs) is a
   capability only the desktop reports.
5. **Serial groups.** The broker leases at most one job per serial group at a time across the fleet, so two agents never
   edit the geometry tool at once.
6. **Permissions: like a subagent launched by the main session.** The worker runs `claude -p --permission-mode auto`
   in a named worktree, with the project's own Claude config folder (for Metaphor, built on the laptop by the mod's
   `scripts/setup/claude.ps1`) and the repo's own settings. A denied call returns to the agent as an error; it adapts
   and lists the denial in its hand-back. Auto-merge through the merge queue stays as the maintainer approved it for
   every Metaphor agent PR. The worker closes four gaps that a headless, top-level session opens:
   - the stamp check (a SubagentStop hook today) is run by the worker when the agent finishes;
   - `core.hooksPath` is set on each new worktree (a desktop-path hook does it today);
   - the game and save folder denies use the laptop's paths;
   - a hook blocks starting the game exe, which is a wording-only rule today.
   The user-level stash guard is installed in the worker's config too.
7. **Local builds.** Ghidra stays per machine. Before a job that needs a local build, the worker computes its key (for
   Ghidra: the exe's SHA-256, plus hook-signatures.json and tools/ghidra/MetaphorBuild.java at the job's base commit)
   and runs the build command when the key differs (`ghidra.ps1 build`; `-Rebuild` when the build script changed).
   Local builds are declared in the worker's config file: name, key inputs, build command. Nothing built from game
   files moves between machines.
8. **Project profiles.** A profile names a repo, its Claude config folder, its setup script, its check command and its
   hand-back checks. A second project adds a profile; the worker code does not change.
9. **Submit, wait, follow up.** `fleet-agent submit` takes a brief file and prints the job id; `fleet-agent wait <id>`
   blocks until the hand-back and prints it. `fleet-agent follow-up <id> "<message>"` sends a merge conflict or review
   note to the same session on the same worker (`claude --resume <session id>`), in the kept worktree, as a new job
   pinned to that worker.
10. **The hand-back** is the job's result: its outcome (`done` or `failed`, with a reason code when failed), PR number
    and link, head commit, auto-merge on or off, check passed or failed with a summary, stamp needed and stamped,
    denied calls, the agent's report, the session id, the worker and the minutes waited at the usage limit. Once the
    job's worktree exists and claude has run in it, a failure (the hand-back checks, the time limit, a claude error)
    **completes the job with a failed hand-back** instead of failing it at the broker. A failed job is not rerun: a
    `derived`-only worker's failures are all retryable at the broker (Q161), so a rerun would start the agent again on
    a new branch, up to three times, each able to open an auto-merge PR. A failed hand-back can be followed up like a
    done one. The broker still fails a job (`/fail`) for what comes before the agent runs (a bad brief, an unknown
    profile, the copy over SSH, a local build, claude that never started) and for the usage limit past its longest
    wait, which is a capacity problem, not the brief's.
11. **Worktrees** are kept until their PR merges or closes; the worker cleans them up then. Each attempt of a job is
    recorded on its own (a rerun after a lost lease gets its own worktree, branch and record), so cleanup reaches every
    attempt and no attempt inherits another's PR. An attempt without a PR goes 7 days after it failed or stopped
    without a hand-back; a done attempt without a PR stays for a human. A failure before claude starts removes the
    fresh worktree and its branch at once.

## Failure handling

| Event | What happens |
|---|---|
| Laptop sleeps or crashes mid-job | The lease expires and the job is queued again; a new run starts from the brief in a fresh worktree. The old branch and its worktree are kept as their own attempt, never overwritten; cleanup removes that worktree 7 days later if it has no PR. |
| The agent ends with an in-scope change unstamped | The worker resumes the session with the stamp check's output, up to twice, then completes the job with a failed hand-back (reason `bad_output`). |
| The time limit, or claude exits with an error, after claude has run | The job completes with a failed hand-back (reason `timeout` or `model_error`), its PR if one was opened, and the session id for a follow-up. |
| The subscription window is full | The worker stops leasing until it resets; a job already running keeps its lease while waiting, and its hand-back says so. A limit that outlasts the longest wait fails the job retryable at the broker (a capacity problem); its attempt stays recorded. |
| A local build fails, or claude cannot start | The job fails at the broker before the agent runs, naming the build and its log; the fresh worktree and branch are removed. |
| The worker's game build differs from the job's | The job is not leased to it (decision 4). |

## Testing

- Unit tests: requirement matching, serial groups, local-build keys, the hand-back shape, follow-up pinning.
- The worker loop against a fake `claude` that writes a known hand-back, including a denied call and a missing stamp.
- One real test job on the laptop, which checks that headless auto mode returns a denied call as an error.

## Open

- The laptop must be on with ProtonVPN quit for setup and the first job; its disk, memory and game build are unchecked.
- More than one job at a time on the laptop: decided after its memory is measured under a real job.
- Whether the setup script finds the laptop's game and save folders or hard-codes the desktop's.
