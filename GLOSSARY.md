# Fleet

A volunteer-computing style job system: a **Broker** hands out **Jobs** to **Workers** running on many
**Backends**, so GPU work (first, Metaphor's cutscene descriptions) runs wherever compute is free.

## Language

### Work

**Job**:
One unit of work the **Broker** hands out: an input, a model and a prompt version, plus an optional **Context**.
_Avoid_: Task, message

**Batch**:
A named group of **Jobs** enqueued together so their progress can be followed as one. A **Job** belongs to at most one.
_Avoid_: Run

**Pass 1**:
The first reading of the game's footage: each **Shot** is described by itself, in any order, caching the result and
recording only what appears in it. Order, first appearances and names belong to Pass 2.
_Avoid_: First pass, extraction

**Shot**:
One continuous take of a cutscene, between two cuts. A **Job** may carry its number in its **Scene**: from 1 in a
chapter run (`manifest.tsv`, `fleet-enqueue --manifest`, ADR 0052); `fleet-enqueue --files` counts from 0.
_Avoid_: Clip, frame, segment

**Piece**:
A part of a **Shot** longer than 30 s, cut so a pass 1 job stays small: at most 30 s, overlapping the next piece by
1 s. Pieces keep the shot's number and count from 1; a shot that isn't split is piece 1.
_Avoid_: Segment, chunk

**Scene**:
A cutscene or other continuous stretch of the game that **Shots** belong to, named by a counter id such as `ch1-s007`,
never by a title.
_Avoid_: Level, chapter

**Data class**:
Who may receive a **Job**'s input: `footage` (video, audio or frames from the game), `derived` (text produced
from the game or its footage, such as descriptions, the script table or the story bible) or `open` (material
that may be shared). Every **Job** states one.
_Avoid_: Job class, sensitivity, tier

**Clearance**:
The **Data classes** a **Worker token** may receive, decided by the **Broker**, never declared by the **Worker**.
_Avoid_: Permission, access level, scope

**Worker token**:
A secret a **Worker** presents to the **Broker**. Named, stored by the broker only as a SHA-256 hash in the token
registry, and carrying its own **Clearance** (ADR 0029). The name, never the token, appears in logs, traces and metrics.
_Avoid_: API key, password

**Capability**:
A prompt version a **Worker**'s **Runner** implements, declared by the **Worker** when it asks for a **Lease**,
together with the models it can run (for `blender-v1`, the pinned Blender versions).
_Avoid_: Skill, feature, job class

**Context**:
Everything besides the input that the prompt depends on, such as Metaphor's story bible and earlier descriptions.
_Avoid_: Background, history

**Render chunk**:
The frame range (and optionally the scene) one `blender-v1` **Job** renders, carried as its **Context** (ADR 0094).
_Avoid_: Tile, slice

**Result**:
The bytes a **Job** produces, stored under its **Result key**.
_Avoid_: Output, answer

**Result key**:
The content address of a **Result**, derived from everything that determines it.
_Avoid_: Result id, cache key

**Entry type**:
The kind of one spoken or described item in a scene's pass 2 output (for example orientation, box, silent). The
type decides which fields it carries and whether the model proposes its **Importance**.
_Avoid_: Entry kind, category

**Cue**:
A movie scene's described moment: one full sentence the mod reads at a time in the movie, pausing the movie while it
plays. It carries `at` (when the movie pauses), `shot_at` (when its first shot starts) and `silence_after` (how long
the quiet lasts after `at`, information only); `at` is never inside a spoken line.
_Avoid_: Caption, description slot

**Shot time** (`shot_at`):
Seconds from the scene's start to the start of the first shot a cue describes.

**Silence after** (`silence_after`):
Seconds from a cue's `at` to the next spoken line, or to the scene's end when none follows. Information for the
narration, not a limit on the cue's length.

**Importance**:
Whether an entry is `essential` (always spoken) or `detail` (spoken only at full verbosity). The model proposes it on
box and silent entries; the maintainer's confirmed value wins in the exported card.
_Avoid_: Priority, weight

**Story bible**:
The maintainer-confirmed notes (who is who, what is going on) that pass 2 reads alongside a chapter's scenes. Text
about the story, never a source of names that are not yet on screen.
_Avoid_: Lore file, context

**Reference scene**:
A scene whose importance the maintainer confirms entry by entry, so the model's proposals can be measured against it.
_Avoid_: Gold scene, test scene

**Agreement**:
How well the model's importance matches the confirmed one over the reference scenes: the recall of essential entries
and Cohen's kappa over both labels. The model's importance is trusted only above the bars in ADR 0067.
_Avoid_: Accuracy, score

### Coordination

**Broker**:
The service that queues **Jobs** and grants **Leases** on them. It never runs a model.
_Avoid_: Server, queue, coordinator

**Job type**:
A kind of **Job** fleet-review can run for a scene: its model, prompt version and **Data class** (defaults in code,
changed in `runner.json`), a prepare command that writes the scene's manifest, its file names (manifest, record,
results folder) and a worker runner for its prompt versions. Pass 1 is the first; enqueue, wait, fetch, the panel
and the chapter-view dots are shared (ADR 0069).
_Avoid_: Pipeline, stage

**Brief**:
The instructions for one Claude Code agent: what to change, in which repo, from which commit, and what to hand back.
An agent **Job**'s input; its **Data class** is `derived`, since a brief can quote facts from the game.
_Avoid_: Prompt, task, ticket

**Serial group**:
A name a **Job** may carry so that at most one **Job** with that name is leased at a time across the fleet, for work
that edits the same files.
_Avoid_: Lane (the Metaphor mod uses it for one agent's batch of issues), lock, queue

**Requirement**:
Something a **Job** needs a **Worker** to hold on its own machine (a game build, a **Local build**, data that never
travels). The **Broker** leases the **Job** only to a **Worker** that reports holding it.
_Avoid_: Dependency, prerequisite

**Lease**:
A **Worker**'s time-limited right to run one **Job**, proven by its lease token.
_Avoid_: Lock, claim, reservation

**Cancelled**:
The state of a **Job** the maintainer stopped with `POST /jobs/{job_id}/cancel` while it was queued or leased. It
is never leased again, and its **Lease** holder's heartbeat and completion are refused like any lost lease. Final;
a done or dead job cannot be cancelled. The other states are queued, leased, done and dead.
_Avoid_: Deleted, aborted, killed

### Execution

**Worker**:
The program that takes **Leases** from the **Broker**, runs **Jobs** with a **Runner**, and stores their
**Results**.
_Avoid_: Agent, client, node

**Runner**:
The part of a **Worker** that turns one **Job** into its **Result**, usually by asking a **Model server**.
_Avoid_: Handler, executor, model

**Local build**:
Something a **Worker** makes on its own machine from private files that never travel (a game install) and files in git
at a **Job**'s commit, such as the Metaphor mod's Ghidra project. Named by a key over those inputs, so a differing key
means it is stale and is rebuilt; it never leaves the machine.
_Avoid_: Cache, artifact, snapshot

**Project profile**:
What a **Worker** needs to run agent **Jobs** for one repo: its Claude config, its setup, its check and its hand-back
checks. A new project adds a profile, not **Worker** code.
_Avoid_: Project config, template

**Model server**:
The process that loads and serves a model (Ollama), separate from the **Worker** and reached over HTTP.
_Avoid_: Backend, inference engine, model runtime

**Backend**:
A place a **Worker** runs: the local PC, a free notebook, Cloud Run, Kubernetes or a homelab VM.
_Avoid_: Host, platform, provider

**Announced release**:
The worker version and **App bundle** SHA-256 the **Broker** serves at `GET /worker-release`, taken from Terraform's
`worker_release` (ADR 0095). Installed workers and the notebook install it when they start; none announced: they
keep what they have.
_Avoid_: Latest release, current version

**App bundle**:
`fleet-worker-app-<version>.zip`, one per release: the launcher scripts, the hash-pinned requirements and the wheel,
flat, and nothing per-machine (ADR 0095).
_Avoid_: Installer, package, wheel
