# Agent jobs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Claude Code brief submitted on the desktop runs as a fleet job on another machine (the laptop first), in its
own worktree, and its hand-back comes back to the desktop, with the broker holding only hashes.

**Architecture:** The broker gains four nullable columns (`transport`, `requires`, `pinned_to`, `serial_group`) and
matches on them in the one claim statement; a serial group is serialised by an advisory lock taken only when a
serial job could be claimed. A new worker runner (`agent-v1`) copies the brief from the desktop over SSH, checks its
hash, runs `claude -p --permission-mode auto` in a fresh worktree, runs the profile's hand-back checks (resuming the
session up to twice), and copies the hand-back back over SSH; the broker records its hash and size. A new console
script `fleet-agent` (broker package) submits, waits and follows up.

**Tech Stack:** Python 3.11, FastAPI + psycopg 3 on PostgreSQL (broker), httpx (worker), pytest, git, gh, OpenSSH
`scp`, PowerShell 7 (worker install script).

**Spec:** `docs/superpowers/specs/2026-12-19-agent-jobs-design.md` (ADR 0117, Proposed). Glossary terms: Brief,
Serial group, Requirement, Local build, Project profile (`GLOSSARY.md`).

## Global Constraints

- No absolute paths into a user profile, no personal info, no portfolio domain in committed files (tests build paths
  from `tmp_path`; defaults come from `LOCALAPPDATA` or the remote home at run time).
- `derived` text (briefs, hand-backs, check output, claude's stdout) is never logged, committed, or sent to the cloud;
  logs and `/fail` details name job ids, hashes, build names and exit codes only.
- Every behaviour change has a test that fails without it; mutation-check the serial lock and the hash refusals
  (Task 9).
- Conventional commit subjects; ADR 0117 stays **Proposed**.
- Windows first: long-lived subprocesses (`claude`, the hand-back checks, local builds) use the render runner's
  job-object containment and tree kill (`worker/src/fleet_worker/render/runner.py:206-230`); paths via `pathlib`.
- Prompt version `agent-v1`; broker model names `claude-sonnet` and `claude-opus`. `claude --model` takes the aliases
  `sonnet` / `opus` (checked with `claude --help`, 2026-12-19), so the runner maps the name to the alias.
- Schema changes are add-only nullable columns in both `SCHEMA` and `MIGRATIONS` (`broker/src/fleet_broker/store.py:45-95`).
- A lease request without `holds` and a job without the new columns behave exactly as today.
- Broker tests need PostgreSQL. For a narrow run start one and export the URL:
  `docker run -d --rm --name fleet-pg -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:18` then
  `export FLEET_TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/postgres` (Bash). `scripts/check.sh`
  starts its own.
- Narrow test commands: broker `cd broker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider <files>`;
  worker `cd worker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider <files>`; scripts
  `uv run --no-project --python 3.11 --with pytest==9.2.0 pytest -q -p no:cacheprovider <files>`.
- Before committing: `bash scripts/check.sh`, or at least the package's narrow tests plus `pre-commit run --files
  <changed files>`; the last task runs the full `scripts/check.sh`.

## Review Focus

1. **The desktop cannot be reached when the worker fetches the brief** (asleep, VPN on): the job fails retryable with
   `bad_input`, no worktree is made, nothing crashes. Pinned in Task 3 (`test_an_unreachable_submitter_fails_retryable`).
2. **The inbox holds a hand-back other than the one the broker recorded** (a lost-lease rerun on another attempt
   overwrote `<job_id>.json`): `fleet-agent wait` refuses with exit 1 and prints nothing from the file. Pinned in
   Task 4 (`test_wait_refuses_a_hand_back_that_does_not_match`).
3. **A job id that is not a safe file name** (`/` and `:` are legal in the broker's `NAME`, `broker/src/fleet_broker/app.py:72`):
   refused before any path is built from it, in the store and in the runner. Pinned in Task 3
   (`test_an_unsafe_job_id_is_refused_before_any_copy`) and Task 5 (`test_an_unsafe_job_id_is_bad_input`).
4. **A brief file that is empty, over 1 MiB, or not UTF-8**: `fleet-agent submit` exits 2, writes nothing to the outbox
   and posts nothing. Pinned in Task 4 (`test_submit_refuses_a_bad_brief_file`).
5. **A follow-up for a job whose worktree was already cleaned up** (its PR merged): fails `bad_input`, not retryable,
   and starts no session. Pinned in Task 6 (`test_a_follow_up_without_a_kept_worktree_is_bad_input`).

Known and accepted (runbook says so): at the usage limit a job keeps its lease, waits `usage_pause_minutes` and
resumes the same session, spending no attempt (spec failure table). Only a limit that outlasts
`usage_max_wait_minutes` (default 6 h) fails the job retryable and pauses the worker; after a third such failure the
job is dead and `fleet-enqueue --requeue <id>` brings it back. The game-launch hook catches the launch forms in its
cases file, not a launch hidden in a variable or a script.

## File Structure

Broker (`broker/src/fleet_broker/`):
- `store.py` (modify): columns, `add()` fields, matching on `holds`/`pinned_to`, serial-group claim, facts in
  `job_states` and `upload_facts`.
- `app.py` (modify): `NewJob`, `LeaseIn.holds`, tailnet lease, tailnet `/complete`, `/upload-url` refusal,
  `/results/download-urls` facts.
- `agent.py` (create): the `fleet-agent` console script (submit, wait, follow-up).
- `broker/pyproject.toml` (modify): `fleet-agent = "fleet_broker.agent:main"`.

Worker (`worker/src/fleet_worker/`):
- `protocol.py`, `http_broker.py`, `loop.py`, `multi.py`, `cli.py` (modify): transport, holds, declared completion,
  `JobFailed.pause_seconds`, the `agent` runner.
- `agent/__init__.py` (create): package docstring.
- `agent/tailnet.py` (create): `ScpTailnet`, `FolderTailnet`, `TailnetStore`.
- `agent/brief.py` (create): `parse_brief`.
- `agent/profile.py` (create): `load_profiles`, `Profile`, `Build`.
- `agent/proc.py` (create): `run_command`, `run_to_file` (tree-killed subprocesses).
- `agent/worktree.py` (create): `add`, `head`, `remove`, `Registry`, `cleanup`.
- `agent/github.py` (create): `gh_pr`, `gh_pr_state`.
- `agent/builds.py` (create): local build keys and refresh.
- `agent/runner.py` (create): `make_agent`.

Tests: `broker/tests/test_agent_store.py`, `test_agent_app.py`, `test_serial_groups.py`, `test_fleet_agent.py`;
`worker/tests/fake_claude.py`, `agent_fixtures.py`, `test_agent_transport.py`, `test_agent_brief.py`,
`test_agent_profile.py`, `test_agent_runner.py`, `test_agent_followup.py`, `test_agent_builds.py`,
`test_cli_agent.py`; `scripts/tests/test_agent_worker.py`.

Install: `scripts/agent-worker/setup.ps1`, `scripts/agent-worker/hooks/no_game_launch.py`,
`scripts/agent-worker/hooks/no_game_launch.cases.json`, `scripts/agent-worker/hooks/no_git_stash.py`,
`scripts/agent-worker/hooks/no_git_stash.cases.json`; `docs/runbook.md` (new section).

### Formats shared by the two packages

The brief file, written by `fleet-agent` into the outbox as `<sha256>.json` (the sha256 of these exact bytes is the
job's `input_sha256`), UTF-8 JSON:

```json
{"schema": "agent-brief-v1", "profile": "metaphor", "base_commit": "<40 hex>", "requires": ["profile:metaphor", "ghidra"],
 "text": "<the brief>", "nonce": "<16 hex>"}
```

A follow-up brief: `{"schema": "agent-brief-v1", "profile": "metaphor", "follow_up_of": "<job id>", "message": "...",
"nonce": "<16 hex>"}`.

The hand-back, written by the worker into the inbox as `<job_id>.json` (its sha256 and size are recorded by the
broker at `/complete`), UTF-8 JSON, schema `agent-handback-v1`, fields: `schema`, `job_id`, `follow_up_of`, `profile`,
`model`, `pr` (`{"number", "url"}` or null), `head_commit`, `auto_merge`, `check` (`{"passed", "summary"}`), `stamp`
(`{"needed", "stamped", "resumes"}`), `denied_calls` (the agent's own list), `denied_tools` (tool names from claude's
`permission_denials`), `report`, `session_id`, `worker`, `usage_wait_minutes` (time the job waited at the usage
limit with its lease held; 0 when it never waited).

---

### Task 1: Broker matching on requirements, pins and transport

**Files:**
- Modify: `broker/src/fleet_broker/store.py:45-95` (SCHEMA, MIGRATIONS), `:122-128` (AVAILABLE_SQL), `:162-164`
  (CLAIM_SQL RETURNING), `:259-271` (Claim), `:377-411` (add), `:417-428` (job_states), `:430-517` (claim,
  claimable), `:567-577` (upload_facts)
- Modify: `broker/src/fleet_broker/app.py:94-110` (NewJob, LeaseIn), `:531-544` (add_job), `:631-656`
  (download-urls), `:660-707` (lease), `:709-735` (upload-url), `:761-782` (complete)
- Modify: `broker/tests/test_store.py:136-147`, `:161-172` (CLAIM_SQL params gain `holds`)
- Test: `broker/tests/test_agent_store.py`, `broker/tests/test_agent_app.py`

**Interfaces:**
- Produces: `JobStore.add(..., transport: str | None = None, requires: list[str] | None = None, pinned_to: str | None = None, serial_group: str | None = None)`;
  `JobStore.claim(now, ttl_seconds, clearance, capabilities, models, leased_by=None, max_leases=None, holds: Collection[str] = ())`;
  `JobStore.claimable(now, clearance, capabilities, models, holds: Collection[str] = ())`;
  `Claim.transport: str | None`; `job_states()` rows gain `transport`, `result_sha256`, `done_by`; `upload_facts()`
  rows gain `transport`.
- HTTP: `POST /jobs` accepts `transport` (`"tailnet"` or absent), `requires` (0..32 names), `pinned_to`,
  `serial_group`. `POST /lease` accepts `holds` (0..32 names, default empty); a tailnet lease is `LeaseOut`'s fields
  plus `"transport": "tailnet"` and never carries URLs. `POST /complete` accepts optional `sha256` and `size`; for a
  tailnet job both are required (422 `result_undeclared`) and no stored object is checked. `POST /upload-url` for a
  tailnet job is 422 `tailnet_job`. `/results/download-urls` never signs a tailnet job and adds `result_sha256` and
  `done_by` to a done one.

- [ ] **Step 1: Write the failing store tests**

`broker/tests/test_agent_store.py`:

```python
"""ADR 0117: a job's requirements, its pin to one worker and its transport, all decided in the one claim statement."""

import psycopg
from conftest import make_store
from fleet_broker.store import result_key_for
from test_store import OLD_SCHEMA  # the pre-ADR-0012 table with one row, 'old'

NOW = 1_800_000_000.0
GAME = "game:548ddc955c176867"


def add(store, job_id, **kw):
    store.add(job_id, "b" * 64, "claude-sonnet", "agent-v1", data_class="derived", now=NOW, **kw)


def claim(store, holds=(), by="laptop"):
    return store.claim(
        NOW, 60, {"derived"}, {"agent-v1"}, {"claude-sonnet"}, leased_by=by, holds=holds
    )


def test_a_job_with_requirements_goes_only_to_a_worker_that_holds_them_all(db_url):
    s = make_store(db_url)
    add(s, "a", requires=["profile:metaphor", GAME])
    assert claim(s, holds=["profile:metaphor"]) is None
    assert claim(s, holds=["profile:metaphor", "game:0000000000000000"]) is None
    got = claim(s, holds=["profile:metaphor", GAME, "ghidra"])
    assert got is not None and got.job_id == "a"


def test_a_job_without_requirements_goes_to_any_worker(db_url):
    s = make_store(db_url)
    add(s, "a")
    assert claim(s).job_id == "a"


def test_an_empty_requirement_list_is_no_requirement(db_url):
    s = make_store(db_url)
    add(s, "a", requires=[])
    assert claim(s).job_id == "a"


def test_a_pinned_job_goes_only_to_its_worker(db_url):
    s = make_store(db_url)
    add(s, "a", pinned_to="laptop")
    assert claim(s, by="desktop") is None
    assert claim(s, by="laptop").job_id == "a"


def test_claimable_counts_requirements_like_the_claim(db_url):
    s = make_store(db_url)
    add(s, "a", requires=["ghidra"])
    args = (NOW, {"derived"}, {"agent-v1"}, {"claude-sonnet"})
    assert s.claimable(*args) == 0
    assert s.claimable(*args, holds=["ghidra"]) == 1


def test_a_tailnet_claim_says_so_and_others_do_not(db_url):
    s = make_store(db_url)
    add(s, "a", transport="tailnet")
    add(s, "b")
    assert claim(s).transport == "tailnet"
    assert claim(s).transport is None


def test_job_states_and_upload_facts_carry_the_tailnet_facts(db_url):
    s = make_store(db_url)
    add(s, "a", transport="tailnet")
    got = claim(s)
    assert s.upload_facts("a", got.lease_token)["transport"] == "tailnet"
    assert s.declare_result("a", got.lease_token, "c" * 64, 12)
    assert s.complete("a", got.lease_token, result_key_for(s.get("a")), now=NOW, done_by="laptop")
    row = s.job_states(["a"], NOW)["a"]
    assert (row["transport"], row["result_sha256"], row["done_by"]) == (
        "tailnet",
        "c" * 64,
        "laptop",
    )


def test_an_older_database_gains_the_agent_columns(db_url):
    with psycopg.connect(db_url, autocommit=True) as db:
        db.execute(OLD_SCHEMA)
    s = make_store(db_url)
    assert {"transport", "requires", "pinned_to", "serial_group"} <= set(s.get("old"))
```

- [ ] **Step 2: Write the failing app tests**

`broker/tests/test_agent_app.py`:

```python
"""ADR 0117 through the HTTP API: holds, pins and tailnet jobs, in local and S3 mode."""

import hashlib

from fastapi.testclient import TestClient
from fleet_broker.app import DATA_CLASSES, create_app
from fleet_broker.registry import parse_registry
from test_app import key_for
from test_presigned import FakeBucket
from test_token_registry import PC, entry, registry_json
from tokens import ADMIN

LAPTOP = "laptop-worker-token-0123456789abcdefghi"  # a test value, not a secret
REG = registry_json(
    entry("laptop", LAPTOP, ["derived", "open"]), entry("pc", PC, ["footage", "derived", "open"])
)
AGENT = {"capabilities": ["agent-v1"], "models": ["claude-sonnet"]}
HANDBACK = b'{"schema": "agent-handback-v1"}'
SHA = hashlib.sha256(HANDBACK).hexdigest()


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


def make(db_url, bucket=None):
    reg = parse_registry(REG, DATA_CLASSES)
    return create_app(
        db_url, "", ADMIN, (), registry=reg, ttl_seconds=60, clock=Clock(), bucket=bucket
    )


def as_(app, token):
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def agent_job(job_id="a1", **kw):
    return {
        "job_id": job_id, "input_sha256": "b" * 64, "model": "claude-sonnet", "prompt_version": "agent-v1",
        "data_class": "derived", "transport": "tailnet", **kw,
    }  # fmt: skip


def enqueue(app, job):
    assert as_(app, ADMIN).post("/jobs", json=job).status_code == 201
    return job


def complete(w, lease, job, **extra):
    body = {
        "job_id": lease["job_id"],
        "lease_token": lease["lease_token"],
        "result_key": key_for(job),
        **extra,
    }
    return w.post("/complete", json=body)


def test_a_job_with_requirements_waits_for_a_worker_that_holds_them(db_url):
    app = make(db_url)
    enqueue(app, agent_job(requires=["profile:metaphor"]))
    w = as_(app, LAPTOP)
    assert w.post("/lease", json=AGENT).status_code == 204
    assert w.post("/lease", json=AGENT | {"holds": ["profile:metaphor"]}).status_code == 200


def test_holds_are_names_and_at_most_32(db_url):
    w = as_(make(db_url), LAPTOP)
    assert w.post("/lease", json=AGENT | {"holds": [f"h{i}" for i in range(33)]}).status_code == 422
    assert w.post("/lease", json=AGENT | {"holds": ["has space"]}).status_code == 422


def test_a_pinned_job_goes_only_to_its_worker(db_url):
    app = make(db_url)
    enqueue(app, agent_job(pinned_to="laptop"))
    assert as_(app, PC).post("/lease", json=AGENT).status_code == 204
    assert as_(app, LAPTOP).post("/lease", json=AGENT).status_code == 200


def test_only_tailnet_is_a_transport(db_url):
    assert as_(make(db_url), ADMIN).post("/jobs", json=agent_job(transport="s3")).status_code == 422


def test_a_tailnet_lease_in_s3_mode_carries_no_urls(db_url):
    bucket = FakeBucket()
    app = make(db_url, bucket)
    enqueue(app, agent_job())
    lease = as_(app, LAPTOP).post("/lease", json=AGENT).json()
    assert lease["transport"] == "tailnet"
    assert "input_url" not in lease and "context_url" not in lease


def test_a_tailnet_job_completes_with_its_hash_and_no_stored_object(db_url):
    bucket = FakeBucket()
    app = make(db_url, bucket)
    job = enqueue(app, agent_job(data_class="open"))  # open: a class the broker would sign
    w = as_(app, LAPTOP)
    lease = w.post("/lease", json=AGENT).json()
    assert complete(w, lease, job, sha256=SHA, size=len(HANDBACK)).status_code == 204
    assert bucket.heads == []  # S3 was never asked
    answer = (
        as_(app, ADMIN)
        .post("/results/download-urls", json={"job_ids": ["a1"], "sign": True})
        .json()
    )
    assert answer["jobs"] == [
        {"job_id": "a1", "state": "done", "attempts": 1, "result_sha256": SHA, "done_by": "laptop"}
    ]


def test_a_tailnet_job_in_local_mode_completes_too(db_url):
    app = make(db_url)
    job = enqueue(app, agent_job())
    w = as_(app, LAPTOP)
    lease = w.post("/lease", json=AGENT).json()
    assert complete(w, lease, job, sha256=SHA, size=len(HANDBACK)).status_code == 204


def test_a_tailnet_completion_needs_its_hash_and_size(db_url):
    app = make(db_url, FakeBucket())
    job = enqueue(app, agent_job())
    w = as_(app, LAPTOP)
    lease = w.post("/lease", json=AGENT).json()
    r = complete(w, lease, job)
    assert (r.status_code, r.json()["code"]) == (422, "result_undeclared")


def test_a_tailnet_job_gets_no_upload_url(db_url):
    app = make(db_url, FakeBucket())
    job = enqueue(app, agent_job())
    w = as_(app, LAPTOP)
    lease = w.post("/lease", json=AGENT).json()
    r = w.post(
        "/upload-url",
        json={
            "job_id": "a1",
            "lease_token": lease["lease_token"],
            "result_key": key_for(job),
            "sha256": SHA,
            "size": 5,
        },
    )
    assert (r.status_code, r.json()["code"]) == (422, "tailnet_job")


def test_a_job_without_a_transport_keeps_the_stored_result_check(db_url):
    # Regression: only tailnet jobs skip the S3 check (ADR 0025).
    app = make(db_url, FakeBucket())
    job = enqueue(app, {k: v for k, v in agent_job().items() if k != "transport"})
    w = as_(app, LAPTOP)
    lease = w.post("/lease", json=AGENT).json()
    assert lease["input_url"]
    r = complete(w, lease, job, sha256=SHA, size=len(HANDBACK))
    assert (r.status_code, r.json()["code"]) == (422, "result_missing")
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `cd broker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_agent_store.py tests/test_agent_app.py`
Expected: FAIL (`TypeError: JobStore.add() got an unexpected keyword argument 'requires'`, and 422s from `extra="forbid"`
for the new fields).

- [ ] **Step 4: Implement the store changes**

In `store.py`, append to the `CREATE TABLE` column list (after `leased_at`, keep the comma rules):

```sql
    leased_at        DOUBLE PRECISION,            -- broker wall clock when the latest lease was granted
    transport        TEXT,                        -- NULL: input and result through the broker; 'tailnet' (ADR 0117)
    requires         TEXT[],                      -- NULL: none; else every name must be in the lease's holds
    pinned_to        TEXT,                        -- NULL: any worker; else only this registry token name
    serial_group     TEXT                         -- NULL: none; at most one unexpired lease per group (ADR 0117)
```

Append to `MIGRATIONS`:

```python
# ADR 0117: agent jobs. 'tailnet': the broker holds only the brief's and the hand-back's hashes.
(("transport", "TEXT"),)
(("requires", "TEXT[]"),)  # names the lease's holds must all include
(("pinned_to", "TEXT"),)  # a follow-up goes back to the worker that did the job
(("serial_group", "TEXT"),)
```

Append to `AVAILABLE_SQL` (before its closing `"""`):

```python
      AND COALESCE(requires, '{}') <@ %(holds)s::text[]
      AND (pinned_to IS NULL OR pinned_to = %(by)s)
```

Change CLAIM_SQL's `RETURNING` to add `transport`:

```python
RETURNING jobs.job_id, input_sha256, model, prompt_version,
          lease_expires_at, attempts, context_sha256,
          COALESCE(data_class, 'footage') AS data_class, transport
```

`Claim` gains, after `data_class`: `transport: str | None = None  # 'tailnet': no URLs, result declared by hash (ADR 0117)`.

`add()` gains keyword parameters `transport: str | None = None, requires: list[str] | None = None, pinned_to: str | None = None, serial_group: str | None = None`
and inserts them:

```python
"INSERT INTO jobs (job_id, input_sha256, model, prompt_version,"

" context_sha256, data_class, enqueued_at, batch, scene, shot,"
" transport, requires, pinned_to, serial_group)"
" VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
(" ON CONFLICT (job_id) DO NOTHING",)
(
    job_id, input_sha256, model, prompt_version, context_sha256, data_class, now, batch, scene, shot,
    transport, list(requires) if requires is not None else None, pinned_to, serial_group,
),  # fmt: skip
```

`job_states()` SELECT becomes:

```python
f"SELECT job_id, {EFFECTIVE_STATE_SQL} AS state, attempts, result_key,"
" COALESCE(data_class, 'footage') AS data_class, transport, result_sha256, done_by FROM jobs"
(" WHERE job_id = ANY(%(ids)s)",)
```

`claim()` gains `holds: Collection[str] = ()` (last parameter; docstring: "`holds`: the requirement names the caller
reports (ADR 0117); a job is leased only if its `requires` are all among them, and a pinned job only to its
`pinned_to` token") and adds `"holds": list(holds),` to the params dict. `claimable()` gains
`holds: Collection[str] = ()` and adds `"holds": list(holds), "by": None,` to its params (a pinned job is never
counted for the anonymous queue reader).

`upload_facts()` SELECT adds `transport` after `result_size`.

In `broker/tests/test_store.py`, add `"holds": [],` to both hand-built CLAIM_SQL param dicts (lines 136-147 and
161-172).

- [ ] **Step 5: Implement the app changes**

In `app.py`, `NewJob` gains:

```python
# ADR 0117 (agent jobs): all optional; a job without them is matched exactly as before
transport: Literal["tailnet"] | None = (
    None  # the input and result move over the tailnet, never the bucket
)
requires: Annotated[list[Name], Field(max_length=MAX_LIST)] | None = None
pinned_to: Name | None = None  # a registry token name: only that worker may lease it
serial_group: Name | None = None
```

`LeaseIn` gains:

```python
    # The requirement names this worker meets (ADR 0117): project profiles, local builds. Optional, so an older
    # worker's request is unchanged.
    holds: Annotated[list[Name], Field(default_factory=list, max_length=MAX_LIST)]
```

`Completion` (the request model at `app.py:154`) gains:

```python
    # ADR 0117: a tailnet job's result never reaches the bucket, so the worker declares it here.
    sha256: Sha256Hex | None = None
    size: Annotated[int, Field(ge=1, le=2**53)] | None = None
```

`add_job` passes `transport=job.transport, requires=job.requires, pinned_to=job.pinned_to, serial_group=job.serial_group`.

`/lease`: pass `holds=want.holds` to `s.claim`, and right after `fields = {...}`:

```python
        if claim.transport == "tailnet":
            # ADR 0117: the brief and the hand-back move over the tailnet; the broker signs nothing for this job.
            return JSONResponse({**LeaseOut(**fields).model_dump(), "transport": "tailnet"})
```

`/upload-url`: after `bucket.check()` and before `holder_key`:

```python
        facts = s.upload_facts(up.job_id, up.lease_token)
        if facts is not None and facts["transport"] == "tailnet":
            return _refuse("tailnet_job", "a tailnet job's result never goes to the bucket", up, who)
```

`/complete` becomes:

```python
    @app.post("/complete", status_code=204, dependencies=worker)
    def complete(done: Completion, request: Request, s: Store):
        who: WorkerToken = request.state.worker
        facts = s.upload_facts(done.job_id, done.lease_token)
        if facts is not None and facts["transport"] == "tailnet":
            refused = _declare_tailnet(done, facts, s, who)
            if refused is not None:
                return refused
        elif bucket is not None:
            refused = _check_stored_result(done, s, who)
            if refused is not None:
                return refused
        # ... the rest unchanged (s.complete, ResultKeyMismatch, 409, metrics)
```

and add beside `_check_stored_result`:

```python
def _declare_tailnet(
    done: Completion, facts: dict, s: JobStore, who: WorkerToken
) -> Response | None:
    """ADR 0117: a tailnet result is on the submitter, not in the bucket. Record the hash and size the lease
    holder declares, so `fleet-agent wait` can check the copy it finds. None: go on to the store's checks."""
    if done.sha256 is None or done.size is None:
        return _refuse("result_undeclared", "a tailnet result needs its sha256 and size", done, who)
    if done.size > max_result_bytes:
        return JSONResponse(
            status_code=413, content={"detail": "result too large", "code": "result_too_large"}
        )
    if facts["state"] == "leased" and result_key_for(facts) == done.result_key:
        if not s.declare_result(done.job_id, done.lease_token, done.sha256, done.size):
            raise HTTPException(status_code=409, detail="lease lost")
    return None  # a wrong key is refused by s.complete with the ADR 0023 code
```

`/results/download-urls`: replace the signing `if` with:

```python
            if job["transport"] == "tailnet":
                # ADR 0117: nothing to sign; the hash lets the submitter check the hand-back it holds.
                if job["state"] == "done":
                    out["result_sha256"] = job["result_sha256"]
                    out["done_by"] = job["done_by"]
            elif body.sign and job["state"] == "done" and job["data_class"] in SIGNABLE:
                key = s3.result_object_key(job["data_class"], job["result_key"])
                out["url"] = bucket.get_url(key)
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `cd broker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_agent_store.py tests/test_agent_app.py tests/test_store.py tests/test_presigned.py tests/test_lease_cap.py tests/test_clearance.py`
Expected: all pass (`N passed`, no failures).

- [ ] **Step 7: Commit**

```bash
git add broker/src/fleet_broker/store.py broker/src/fleet_broker/app.py broker/tests/test_store.py broker/tests/test_agent_store.py broker/tests/test_agent_app.py
git commit -m "feat(broker): requirements, pinned follow-ups and tailnet jobs (ADR 0117)"
```

---

### Task 2: Serial groups, race-free

**Files:**
- Modify: `broker/src/fleet_broker/store.py` (CLAIM_SQL becomes the plain variant; add `CLAIM_SERIAL_SQL`,
  `SERIAL_WAITING_SQL`, `SERIAL_LOCK_SPACE`; `claim()`)
- Test: `broker/tests/test_serial_groups.py`

**Interfaces:**
- Consumes: `JobStore.add(..., serial_group=...)` (Task 1).
- Produces: `SERIAL_LOCK_SPACE = 45`; `CLAIM_SQL` (excludes every job with a serial group); `CLAIM_SERIAL_SQL`;
  `SERIAL_WAITING_SQL`. `claim()` signature unchanged.

- [ ] **Step 1: Write the failing tests**

`broker/tests/test_serial_groups.py`:

```python
"""ADR 0117: at most one unexpired lease per serial group across the fleet. A claim that could take a serial job
takes the serial advisory lock first, so two workers can never both pass the "group is free" check."""

import threading

import psycopg
from conftest import make_store
from fleet_broker.store import CLAIM_SQL, SERIAL_LOCK_SPACE, result_key_for

NOW = 1_800_000_000.0


def add(s, job_id, group=None):
    s.add(
        job_id,
        "b" * 64,
        "claude-sonnet",
        "agent-v1",
        data_class="derived",
        now=NOW,
        serial_group=group,
    )


def claim(s, by="w1", now=NOW):
    return s.claim(now, 60, {"derived"}, {"agent-v1"}, {"claude-sonnet"}, leased_by=by)


def test_one_job_per_group_at_a_time(db_url):
    s = make_store(db_url)
    add(s, "a", "geometry")
    add(s, "b", "geometry")
    assert claim(s).job_id == "a"
    assert claim(s, by="w2") is None


def test_other_jobs_still_flow_while_a_group_is_busy(db_url):
    s = make_store(db_url)
    add(s, "a", "geometry")
    add(s, "b", "geometry")
    add(s, "c")
    assert [claim(s).job_id, claim(s).job_id, claim(s)] == ["a", "c", None]


def test_two_groups_are_independent(db_url):
    s = make_store(db_url)
    add(s, "a", "geometry")
    add(s, "b", "guidance")
    assert [claim(s).job_id, claim(s).job_id] == ["a", "b"]


def test_a_finished_job_frees_its_group(db_url):
    s = make_store(db_url)
    add(s, "a", "geometry")
    add(s, "b", "geometry")
    got = claim(s)
    assert s.complete("a", got.lease_token, result_key_for(s.get("a")), now=NOW)
    assert claim(s).job_id == "b"


def test_a_cancelled_job_frees_its_group(db_url):
    s = make_store(db_url)
    add(s, "a", "geometry")
    add(s, "b", "geometry")
    claim(s)
    assert s.cancel("a") == "cancelled"
    assert claim(s).job_id == "b"


def test_an_expired_lease_does_not_hold_its_group(db_url):
    s = make_store(db_url)
    add(s, "a", "geometry")
    add(s, "b", "geometry")
    claim(s)
    # a's lease ran out: the group is free again, and a (the oldest) is taken first; b still waits behind it
    assert claim(s, by="w2", now=NOW + 60).job_id == "a"
    assert claim(s, by="w3", now=NOW + 60) is None


def test_the_plain_claim_never_takes_a_serial_job(db_url):
    # The race the lock closes: a serial job enqueued between a claim's check and its statement must not be
    # claimable by the unlocked statement.
    s = make_store(db_url)
    add(s, "a", "geometry")
    params = {
        "now": NOW, "max_attempts": 3, "clearance": ["derived"], "capabilities": ["agent-v1"],
        "models": ["claude-sonnet"], "token": "t", "expires": NOW + 60, "by": "w", "max_leases": None, "holds": [],
    }  # fmt: skip
    with s.pool.connection() as conn:
        assert conn.execute(CLAIM_SQL, params).fetchone() is None


def test_two_workers_cannot_both_lease_one_group(db_url):
    # READ COMMITTED would let both claims see the group free and take a and b (SKIP LOCKED) without the lock.
    s = make_store(db_url)
    add(s, "a", "geometry")
    add(s, "b", "geometry")
    holder = psycopg.connect(db_url, autocommit=True)
    try:
        holder.execute("SELECT pg_advisory_lock(%s::integer, 0)", (SERIAL_LOCK_SPACE,))
        got = []
        threads = [
            threading.Thread(target=lambda n=n: got.append(claim(s, by=n))) for n in ("w1", "w2")
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(0.5)
        assert all(t.is_alive() for t in threads), "a serial claim did not wait for the serial lock"
        holder.execute("SELECT pg_advisory_unlock(%s::integer, 0)", (SERIAL_LOCK_SPACE,))
        for t in threads:
            t.join(10)
        assert not any(t.is_alive() for t in threads)
        assert [c.job_id for c in got if c is not None] == ["a"]
    finally:
        holder.close()


def test_a_claim_with_no_serial_job_in_reach_takes_no_lock(db_url):
    s = make_store(db_url)
    add(s, "a")
    holder = psycopg.connect(db_url, autocommit=True)
    try:
        holder.execute("SELECT pg_advisory_lock(%s::integer, 0)", (SERIAL_LOCK_SPACE,))
        got = []
        t = threading.Thread(target=lambda: got.append(claim(s)))
        t.start()
        t.join(5)
        assert not t.is_alive() and got[0].job_id == "a"
    finally:
        holder.close()
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd broker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_serial_groups.py`
Expected: FAIL (`ImportError: cannot import name 'SERIAL_LOCK_SPACE'`).

- [ ] **Step 3: Implement**

In `store.py`, after `LEASE_CAP_LOCK_SPACE = 44`:

```python
# Serial groups (ADR 0117): one lock for every group, taken only by a claim that could lease a serial job. Agent jobs
# are a handful an hour, so one lock costs nothing; per-group locks would need the group before the claim picks it.
SERIAL_LOCK_SPACE = 45
# The claim that could not see a serial job when it looked: it may not take one now either (one enqueued since then
# must wait for a claim that holds the lock).
PLAIN_SERIAL_SQL = "      AND serial_group IS NULL"
# Under the serial lock: a serial job only while no other job of its group holds an unexpired lease.
FREE_SERIAL_SQL = """
      AND (serial_group IS NULL OR NOT EXISTS (
          SELECT 1 FROM jobs AS busy
          WHERE busy.serial_group = jobs.serial_group AND busy.job_id <> jobs.job_id
            AND busy.state = 'leased' AND busy.lease_expires_at > %(now)s
      ))
"""
SERIAL_WAITING_SQL = f"SELECT EXISTS (SELECT 1 FROM jobs WHERE {AVAILABLE_SQL} AND serial_group IS NOT NULL) AS waiting"
```

Replace the `CLAIM_SQL = f"""..."""` definition with a builder and two statements (keep the comment above it):

```python
def _claim_sql(serial_sql: str) -> str:
    return f"""
WITH candidate AS (
    SELECT job_id FROM jobs
    WHERE {AVAILABLE_SQL}
    {CAP_SQL}
    {serial_sql}
    ORDER BY seq
    LIMIT 1
    FOR UPDATE SKIP LOCKED
)
UPDATE jobs SET state = 'leased', lease_token = %(token)s,
                lease_expires_at = %(expires)s, attempts = attempts + 1, leased_by = %(by)s,
                leased_at = %(now)s
FROM candidate
WHERE jobs.job_id = candidate.job_id
RETURNING jobs.job_id, input_sha256, model, prompt_version,
          lease_expires_at, attempts, context_sha256,
          COALESCE(data_class, 'footage') AS data_class, transport
"""


CLAIM_SQL = _claim_sql(PLAIN_SERIAL_SQL)
CLAIM_SERIAL_SQL = _claim_sql(FREE_SERIAL_SQL)
```

In `claim()`, build the params dict once before the `with`, then inside `with conn.transaction():` replace the
`row = conn.execute(CLAIM_SQL, {...})` statement with:

```python
                # Serial groups (ADR 0117): look without a lock; only a claim that could take a serial job queues
                # on the lock, and under it reads the groups' leases fresh (READ COMMITTED: a new snapshot per
                # statement), so two such claims never both see a group free.
                serial = conn.execute(SERIAL_WAITING_SQL, params).fetchone()["waiting"]
                if serial:
                    conn.execute("SELECT pg_advisory_xact_lock(%s::integer, 0)", (SERIAL_LOCK_SPACE,))
                row = conn.execute(CLAIM_SERIAL_SQL if serial else CLAIM_SQL, params).fetchone()
```

Extend the `claim()` docstring with one paragraph: "A job with a serial group (ADR 0117) is leased only while no other
job of its group holds an unexpired lease; claims that could take one take turns under SERIAL_LOCK_SPACE."

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd broker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_serial_groups.py tests/test_store.py tests/test_lease_cap.py tests/test_agent_store.py`
Expected: all pass, including `test_the_claim_is_served_by_the_partial_index` (the extra filter keeps the index scan).

- [ ] **Step 5: Commit**

```bash
git add broker/src/fleet_broker/store.py broker/tests/test_serial_groups.py
git commit -m "feat(broker): serial groups lease one job per group at a time (ADR 0117)"
```

---

### Task 3: Worker transport over the tailnet

**Files:**
- Modify: `worker/src/fleet_worker/protocol.py:63-80` (Lease), `worker/src/fleet_worker/http_broker.py:45-105,171-191`,
  `worker/src/fleet_worker/loop.py:114-127` (JobFailed), `:216-272` (Worker init, `_store_for`), `:434-440`
  (complete), `:488-494` (run), `worker/src/fleet_worker/multi.py:12-26`, `worker/tests/fakes.py` (DeclaringBroker)
- Create: `worker/src/fleet_worker/agent/__init__.py`, `worker/src/fleet_worker/agent/tailnet.py`
- Test: `worker/tests/test_agent_transport.py`

**Interfaces:**
- Consumes: the broker's tailnet lease (`"transport": "tailnet"`) and `/complete` `sha256`/`size` (Task 1).
- Produces: `Lease.transport: str | None = None`; `HttpBroker(client, capabilities, models, clock=..., allow_http=False, holds: Collection[str] = ())`;
  `HttpBroker.complete(lease, result_key, declared: tuple[str, int] | None = None)`;
  `JobFailed(reason, detail, retryable, pause_seconds: float = 0.0)`;
  `Worker(..., tailnet_store: Callable[[Lease], ResultStore] | None = None)`; `MultiRunner.holds: frozenset[str]`;
  `fleet_worker.agent.tailnet`: `TailnetError`, `ScpTailnet(host, outbox, inbox, run=subprocess.run, scp="scp")`
  with `fetch(name, dest)` / `send(src, name)`, `FolderTailnet(outbox, inbox)` (same methods),
  `scp_tailnet_from_env(env) -> ScpTailnet`, `TailnetStore(lease, tailnet)` with `fetch_input_to(dest)`,
  `exists(key) -> False`, `put(key, data)`, `declared: tuple[str, int] | None`; `SAFE_NAME` (compiled regex).
  `fakes.DeclaringBroker(leases, clock)` with `declared_completions: list[tuple[Lease, str, tuple[str, int] | None]]`.

- [ ] **Step 1: Write the failing tests**

Add to `worker/tests/fakes.py`:

```python
class DeclaringBroker(FakeBroker):
    """A broker for tailnet jobs (ADR 0117): the result is on the submitter, declared by hash and size, so it is
    never in the worker's store."""

    def __init__(self, leases: list[Lease], clock: FakeClock) -> None:
        super().__init__(leases, FakeStore(), clock)
        self.declared_completions: list[tuple[Lease, str, tuple[str, int] | None]] = []

    def complete(
        self, lease: Lease, result_key: str, declared: tuple[str, int] | None = None
    ) -> None:
        self.declared_completions.append((lease, result_key, declared))
```

`worker/tests/test_agent_transport.py`:

```python
"""ADR 0117: an agent job's brief and hand-back move over the tailnet (scp), checked by hash; the broker gets the
hand-back's hash and size at /complete."""

import hashlib
import json
import subprocess

import httpx
import pytest
from fakes import DeclaringBroker, FakeBroker, FakeClock, FakeStore, declares
from fleet_worker.agent.tailnet import (
    FolderTailnet,
    ScpTailnet,
    TailnetError,
    TailnetStore,
    scp_tailnet_from_env,
)
from fleet_worker.backoff import Backoff
from fleet_worker.http_broker import HttpBroker
from fleet_worker.loop import JobFailed, TransientError, Worker
from fleet_worker.multi import MultiRunner
from fleet_worker.protocol import Job, Lease

BRIEF = b'{"schema": "agent-brief-v1"}'
SHA = hashlib.sha256(BRIEF).hexdigest()
OUTBOX = "AppData/Local/fleet/agent/outbox"
INBOX = "AppData/Local/fleet/agent/inbox"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tailnet_lease(clock, job_id="agent-1", input_sha=SHA) -> Lease:
    return Lease(
        Job(job_id, input_sha, "claude-sonnet", "agent-v1"),
        "tok",
        600,
        clock(),
        transport="tailnet",
    )


def folders(tmp_path) -> FolderTailnet:
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / f"{SHA}.json").write_bytes(BRIEF)
    return FolderTailnet(tmp_path / "out", tmp_path / "in")


# --- scp ---


def test_scp_tailnet_copies_from_the_outbox_and_to_the_inbox(tmp_path):
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    t = ScpTailnet("desktop", OUTBOX, INBOX, run=run)
    t.fetch(f"{SHA}.json", tmp_path / "b.json")
    t.send(tmp_path / "h.json", "agent-1.json")
    opts = ["scp", "-q", "-B", "-o", "ConnectTimeout=15"]
    assert calls == [
        [*opts, f"desktop:{OUTBOX}/{SHA}.json", str(tmp_path / "b.json")],
        [*opts, str(tmp_path / "h.json"), f"desktop:{INBOX}/agent-1.json"],
    ]


def test_a_failed_scp_is_a_tailnet_error(tmp_path):
    t = ScpTailnet(
        "desktop",
        OUTBOX,
        INBOX,
        run=lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "x"),
    )
    with pytest.raises(TailnetError, match="scp exit 1"):
        t.fetch("a.json", tmp_path / "a.json")


def test_the_tailnet_comes_from_the_environment_with_default_folders():
    t = scp_tailnet_from_env({"FLEET_AGENT_SUBMITTER": "desktop"})
    assert (t.host, t.outbox, t.inbox) == ("desktop", OUTBOX, INBOX)


@pytest.mark.parametrize("host", ["", "-oProxyCommand=x", "a b", "desk:top"])
def test_a_submitter_that_could_be_an_scp_option_is_refused(host):
    with pytest.raises(SystemExit, match="FLEET_AGENT_SUBMITTER"):
        scp_tailnet_from_env({"FLEET_AGENT_SUBMITTER": host})


# --- the store ---


def test_the_store_fetches_the_brief_and_checks_its_hash(tmp_path):
    store = TailnetStore(tailnet_lease(FakeClock()), folders(tmp_path))
    store.fetch_input_to(tmp_path / "got.json")
    assert (tmp_path / "got.json").read_bytes() == BRIEF


def test_a_brief_that_does_not_match_its_hash_is_refused_for_good(tmp_path):
    store = TailnetStore(tailnet_lease(FakeClock(), input_sha="0" * 64), folders(tmp_path))
    (tmp_path / "out" / f"{'0' * 64}.json").write_bytes(b"something else")
    with pytest.raises(JobFailed) as e:
        store.fetch_input_to(tmp_path / "got.json")
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)


def test_an_unreachable_submitter_fails_retryable(tmp_path):
    class Down:
        def fetch(self, name, dest):
            raise TailnetError("scp exit 255")

    with pytest.raises(JobFailed) as e:
        TailnetStore(tailnet_lease(FakeClock()), Down()).fetch_input_to(tmp_path / "got.json")
    assert (e.value.reason, e.value.retryable) == ("bad_input", True)


@pytest.mark.parametrize("job_id", ["../x", "a/b", "a:b", "a b"])
def test_an_unsafe_job_id_is_refused_before_any_copy(tmp_path, job_id):
    with pytest.raises(JobFailed) as e:
        TailnetStore(tailnet_lease(FakeClock(), job_id=job_id), folders(tmp_path)).fetch_input_to(
            tmp_path / "g"
        )
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert not (tmp_path / "g").exists()


def test_put_copies_the_hand_back_to_the_inbox_and_declares_it(tmp_path):
    store = TailnetStore(tailnet_lease(FakeClock()), folders(tmp_path))
    assert store.exists("k") is False and store.declared is None
    store.put("k", b"hand-back")
    assert (tmp_path / "in" / "agent-1.json").read_bytes() == b"hand-back"
    assert store.declared == (sha(b"hand-back"), 9)


def test_a_failed_hand_back_copy_is_transient(tmp_path):
    class Down:
        def send(self, src, name):
            raise TailnetError("scp exit 255")

    with pytest.raises(TransientError):
        TailnetStore(tailnet_lease(FakeClock()), Down()).put("k", b"x")


# --- the loop ---


def test_a_tailnet_job_runs_through_the_loop_and_completes_with_the_declared_hash(tmp_path):
    clock = FakeClock()
    lease = tailnet_lease(clock)
    broker = DeclaringBroker([lease], clock)

    def runner(job, keepalive, /, fetch_input=None):
        dest = tmp_path / "got.json"
        fetch_input(dest)
        return b"hand-back for " + dest.read_bytes()

    runner.wants_input = True
    declares(runner, "agent-v1", models=("claude-sonnet",))
    tailnet = folders(tmp_path)
    w = Worker(
        broker, FakeStore(), runner, clock=clock, tailnet_store=lambda l: TailnetStore(l, tailnet)
    )
    assert w.run_once() == "ran"
    out = (tmp_path / "in" / "agent-1.json").read_bytes()
    assert out == b"hand-back for " + BRIEF
    assert broker.declared_completions == [(lease, lease.job.result_key, (sha(out), len(out)))]


def test_a_tailnet_lease_without_a_tailnet_store_stops_the_worker():
    clock = FakeClock()
    runner = declares(lambda job, keepalive: b"x", "agent-v1", models=("claude-sonnet",))
    w = Worker(DeclaringBroker([tailnet_lease(clock)], clock), FakeStore(), runner, clock=clock)
    with pytest.raises(RuntimeError, match="tailnet"):
        w.run_once()


def test_a_failure_with_a_pause_waits_at_least_that_long():
    clock = FakeClock()
    broker = FakeBroker(
        [Lease(Job("j", "a" * 64, "m", "v1"), "t", 60, clock())], FakeStore(), clock
    )

    def runner(job, keepalive, /):
        raise JobFailed("model_error", "usage limit", retryable=True, pause_seconds=3600)

    declares(runner, "v1", models=("m",))
    slept, polls = [], iter([False, True])
    Worker(broker, FakeStore(), runner, clock=clock).run(
        should_stop=lambda: next(polls), sleep=slept.append, backoff=Backoff(rng=lambda: 0.5)
    )
    assert slept == [3600]
    assert broker.failed[0][1:] == ("model_error", "usage limit", True)


# --- HTTP and MultiRunner ---

LEASE_BODY = {
    "job_id": "agent-1", "input_sha256": SHA, "model": "claude-sonnet", "prompt_version": "agent-v1",
    "lease_token": "t", "ttl_seconds": 60, "attempts": 1,
}  # fmt: skip


def http(handler, holds=()):
    client = httpx.Client(base_url="http://broker", transport=httpx.MockTransport(handler))
    return HttpBroker(
        client, {"agent-v1"}, {"claude-sonnet"}, clock=FakeClock(), allow_http=True, holds=holds
    )


def test_lease_sends_holds_and_reads_the_transport():
    seen = []

    def handler(r):
        seen.append(json.loads(r.content))
        return httpx.Response(200, json=LEASE_BODY | {"transport": "tailnet"})

    lease = http(handler, holds={"profile:metaphor", "ghidra"}).lease()
    assert seen == [
        {
            "capabilities": ["agent-v1"],
            "models": ["claude-sonnet"],
            "holds": ["ghidra", "profile:metaphor"],
        }
    ]
    assert lease.transport == "tailnet" and lease.input_url is None


def test_complete_with_a_declared_result_sends_its_hash_and_size():
    seen = []

    def handler(r):
        seen.append(json.loads(r.content))
        return httpx.Response(204)

    b = http(handler)
    lease = tailnet_lease(FakeClock())
    b.complete(lease, "k" * 64, declared=("s" * 64, 12))
    b.complete(lease, "k" * 64)
    assert seen == [
        {
            "job_id": "agent-1",
            "lease_token": "tok",
            "result_key": "k" * 64,
            "sha256": "s" * 64,
            "size": 12,
        },
        {"job_id": "agent-1", "lease_token": "tok", "result_key": "k" * 64},
    ]


def test_a_multirunner_holds_what_its_runners_hold():
    a = declares(lambda job, keepalive: b"", "v1")
    b = declares(lambda job, keepalive: b"", "agent-v1")
    b.holds = frozenset({"profile:metaphor"})
    assert MultiRunner([a, b]).holds == frozenset({"profile:metaphor"})
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd worker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_agent_transport.py`
Expected: FAIL (`ModuleNotFoundError: No module named 'fleet_worker.agent'`).

- [ ] **Step 3: Implement the plumbing**

`protocol.py`, `Lease` gains after `context_url`:

```python
    # "tailnet" (ADR 0117): the input and the result move over the tailnet, so the worker uses its tailnet store and
    # declares the result's hash at /complete. None: as before.
    transport: str | None = None
```

`http_broker.py`: `__init__` gains `holds: Collection[str] = ()` (after `allow_http`) and stores
`self.holds = sorted(holds)`. `lease()`:

```python
        body = {"capabilities": self.capabilities, "models": self.models}
        if self.holds:  # only when there are some: an older broker refuses unknown fields
            body["holds"] = self.holds
        r = self._post("/lease", json=body)
```

and passes `transport=body.get("transport"),` to `Lease(...)` (rename the response variable so it does not shadow
the request body: `answer = r.json()` and use `answer[...]` below). `complete()`:

```python
    def complete(self, lease: Lease, result_key: str, declared: tuple[str, int] | None = None) -> None:
        """`declared`: (sha256 hex, size) of a result the broker cannot see (a tailnet job, ADR 0117)."""
        body = {"job_id": lease.job.job_id, "lease_token": lease.lease_token, "result_key": result_key}
        if declared is not None:
            body["sha256"], body["size"] = declared
        r = self._post("/complete", json=body)
        # ... the status handling below is unchanged
```

`loop.py`, `JobFailed.__init__` gains `pause_seconds: float = 0.0`; store `self.pause_seconds = max(0.0, float(pause_seconds))`
and add to the docstring: "pause_seconds: wait at least this long before the next lease (the subscription's usage
limit, ADR 0117)."

`Worker.__init__` gains `tailnet_store: Callable[[Lease], ResultStore] | None = None` (after `url_store`), stored as
`self.tailnet_store`. `_store_for` starts with:

```python
        if lease.transport == "tailnet":
            if self.tailnet_store is None:
                raise RuntimeError("the broker sent a tailnet job but this worker has no tailnet transport")
            return self.tailnet_store(lease)
```

Add a method and use it for the completion after a run (line 440; the cached path at line 422 stays as it is, a
tailnet store never reports a stored result):

```python
    def _complete(self, store: ResultStore, key: str) -> None:
        """A store that keeps the result where the broker cannot look (the tailnet store) declares its hash."""
        declared = getattr(store, "declared", None)
        if declared is None:
            self.broker.complete(self.lease, key)
        else:
            self.broker.complete(self.lease, key, declared=declared)
```

```python
                self._retry(lambda: self._complete(store, key))
```

In `run()`, the `except JobFailed` branch sleeps `sleep(max(backoff.next_delay(), e.pause_seconds))`.

`multi.py`: `self.holds = frozenset().union(*(getattr(r, "holds", frozenset()) for r in runners))`.

- [ ] **Step 4: Implement the tailnet module**

`worker/src/fleet_worker/agent/__init__.py`:

```python
"""Agent jobs (ADR 0117): a Claude Code brief run headless on this worker, its brief and hand-back moved over the
tailnet by SSH. Everything here is `derived`: never logged, never sent to the broker beyond hashes."""
```

`worker/src/fleet_worker/agent/tailnet.py`:

```python
"""The brief and the hand-back over the tailnet (ADR 0117): scp from the submitter's outbox, scp to its inbox. The
broker holds only their hashes; the store checks the brief's against the job's input_sha256 before anyone reads it."""

import hashlib
import re
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Protocol

from ..loop import JobFailed, TransientError
from ..protocol import Lease

# A job id or file name used on both machines: no separator, no drive, no option-like start.
SAFE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,199}")
_HOST = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}"
)  # an SSH config alias or a tailnet name; never "-o..."
DEFAULT_OUTBOX = (
    "AppData/Local/fleet/agent/outbox"  # relative to the submitter's home (Windows OpenSSH)
)
DEFAULT_INBOX = "AppData/Local/fleet/agent/inbox"
SCP_TIMEOUT = 600


class TailnetError(Exception):
    """A copy failed. The message is the exit code only: scp's own text can name hosts and paths."""


class Tailnet(Protocol):
    def fetch(self, name: str, dest: Path) -> None: ...

    def send(self, src: Path, name: str) -> None: ...


class ScpTailnet:
    def __init__(
        self, host: str, outbox: str, inbox: str, run: Callable = subprocess.run, scp: str = "scp"
    ) -> None:
        self.host, self.outbox, self.inbox = host, outbox.rstrip("/"), inbox.rstrip("/")
        self.run, self.scp = run, scp

    def _copy(self, src: str, dst: str) -> None:
        # -B: never prompt (keys only); -q: no progress meter in the worker log
        argv = [self.scp, "-q", "-B", "-o", "ConnectTimeout=15", src, dst]
        try:
            proc = self.run(argv, capture_output=True, text=True, timeout=SCP_TIMEOUT, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise TailnetError(f"scp did not run: {type(e).__name__}") from None
        if proc.returncode != 0:
            raise TailnetError(f"scp exit {proc.returncode}")

    def fetch(self, name: str, dest: Path) -> None:
        self._copy(f"{self.host}:{self.outbox}/{name}", str(dest))

    def send(self, src: Path, name: str) -> None:
        self._copy(str(src), f"{self.host}:{self.inbox}/{name}")


class FolderTailnet:
    """Both folders on this machine: the tests' stand-in, and a submitter that is also the worker."""

    def __init__(self, outbox: Path, inbox: Path) -> None:
        self.outbox, self.inbox = Path(outbox), Path(inbox)

    def fetch(self, name: str, dest: Path) -> None:
        try:
            dest.write_bytes((self.outbox / name).read_bytes())
        except OSError as e:
            raise TailnetError(type(e).__name__) from None

    def send(self, src: Path, name: str) -> None:
        self.inbox.mkdir(parents=True, exist_ok=True)
        (self.inbox / name).write_bytes(src.read_bytes())


def scp_tailnet_from_env(env: Mapping[str, str]) -> ScpTailnet:
    host = env.get("FLEET_AGENT_SUBMITTER", "").strip()
    if not _HOST.fullmatch(host):
        raise SystemExit(
            "fleet-worker: FLEET_AGENT_SUBMITTER must be an SSH host alias (letters, digits, . _ -)"
        )
    outbox = env.get("FLEET_AGENT_REMOTE_OUTBOX", "").strip() or DEFAULT_OUTBOX
    inbox = env.get("FLEET_AGENT_REMOTE_INBOX", "").strip() or DEFAULT_INBOX
    for name, value in (("FLEET_AGENT_REMOTE_OUTBOX", outbox), ("FLEET_AGENT_REMOTE_INBOX", inbox)):
        if value.startswith("-") or any(c in value for c in "\n\r:"):
            raise SystemExit(f"fleet-worker: {name} must be a plain folder path on the submitter")
    return ScpTailnet(host, outbox, inbox)


class TailnetStore:
    """The ResultStore for one tailnet lease: the input is `<input_sha256>.json` in the submitter's outbox, the result
    goes to `<job_id>.json` in its inbox, and `declared` tells the loop what to report at /complete."""

    def __init__(self, lease: Lease, tailnet: Tailnet) -> None:
        self.lease, self.tailnet = lease, tailnet
        self.declared: tuple[str, int] | None = None

    def fetch_input_to(self, dest: Path) -> None:
        job = self.lease.job
        if not SAFE_NAME.fullmatch(job.job_id):
            raise JobFailed("bad_input", "job id is not a safe file name", retryable=False)
        try:
            self.tailnet.fetch(f"{job.input_sha256}.json", dest)
        except TailnetError as e:
            raise JobFailed(
                "bad_input", f"brief not reachable over the tailnet ({e})", retryable=True
            ) from None
        if hashlib.sha256(dest.read_bytes()).hexdigest() != job.input_sha256:
            dest.unlink(missing_ok=True)
            raise JobFailed("bad_input", "brief does not match its hash", retryable=False)

    def exists(self, key: str) -> bool:
        return False  # the hand-back is on the submitter; a rerun makes a new one

    def put(self, key: str, data: bytes) -> None:
        job_id = self.lease.job.job_id
        if not SAFE_NAME.fullmatch(
            job_id
        ):  # checked at fetch already; a backstop for a path built from it
            raise ValueError("job id is not a safe file name")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "handback.json"
            src.write_bytes(data)
            try:
                self.tailnet.send(src, f"{job_id}.json")
            except TailnetError as e:
                raise TransientError(f"hand-back copy failed ({e})") from None
        self.declared = (hashlib.sha256(data).hexdigest(), len(data))
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `cd worker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_agent_transport.py tests/test_loop.py tests/test_http_broker.py tests/test_multi_runner.py tests/test_fail.py tests/test_url_store.py`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add worker/src/fleet_worker/protocol.py worker/src/fleet_worker/http_broker.py worker/src/fleet_worker/loop.py worker/src/fleet_worker/multi.py worker/src/fleet_worker/agent worker/tests/fakes.py worker/tests/test_agent_transport.py
git commit -m "feat(worker): tailnet transport for agent jobs, declared completions, failure pauses (ADR 0117)"
```

---

### Task 4: `fleet-agent submit` and `fleet-agent wait`

**Files:**
- Create: `broker/src/fleet_broker/agent.py`
- Modify: `broker/pyproject.toml` (`[project.scripts]`)
- Test: `broker/tests/test_fleet_agent.py`

**Interfaces:**
- Consumes: `enqueue.post_job_with_retries(base_url, token, job, allow_http)` (`enqueue.py:386`);
  `transfer.job_states(base_url, token, job_ids, *, sign, allow_http)` (`transfer.py:185`) answering
  `result_sha256` and `done_by` for done tailnet jobs (Task 1); `transfer.broker_from_env(env)` (`transfer.py:235`).
- Produces: `fleet_broker.agent.main(argv: list[str] | None = None, env: dict[str, str] | None = None, sleep=time.sleep, clock=time.monotonic) -> int`;
  `write_brief(outbox: Path, doc: dict) -> str` (the sha256); `job_id_for(sha: str) -> str`;
  `read_handback(env, job_id, sha) -> dict`; `folder(env, name, leaf) -> Path`; `PROMPT_VERSION`, `BRIEF_SCHEMA`,
  `MODELS`, `Refused`. Exit codes: 0 ok, 1 refused or failed job, 2 bad arguments, 3 `wait --timeout` ran out.

- [ ] **Step 1: Write the failing tests**

`broker/tests/test_fleet_agent.py`:

```python
"""fleet-agent (ADR 0117): the brief stays on this machine (outbox, by hash), the broker gets a tailnet job, and wait
checks the hand-back in the inbox against the broker's hash."""

import hashlib
import json

import pytest
from fleet_broker import agent, enqueue, transfer
from tokens import ADMIN

BASE = "c" * 40


@pytest.fixture
def env(tmp_path):
    return {
        "FLEET_ADMIN_TOKEN": ADMIN,
        "FLEET_BROKER_URL": "https://broker.example",
        "FLEET_AGENT_OUTBOX": str(tmp_path / "out"),
        "FLEET_AGENT_INBOX": str(tmp_path / "in"),
    }


@pytest.fixture
def posted(monkeypatch):
    jobs = []
    monkeypatch.setattr(
        enqueue,
        "post_job_with_retries",
        lambda url, tok, job, allow_http=False: jobs.append(job) or 201,
    )
    return jobs


def brief_file(tmp_path, text="Fix the geometry tool."):
    p = tmp_path / "brief.md"
    p.write_text(text, encoding="utf-8")
    return str(p)


def states(monkeypatch, *answers):
    seq = iter(answers)
    asked = []

    def job_states(base_url, token, job_ids, *, sign, allow_http=False):
        asked.append((job_ids, sign))
        return [next(seq)]

    monkeypatch.setattr(transfer, "job_states", job_states)
    return asked


def test_submit_writes_the_brief_by_its_hash_and_queues_a_tailnet_job(
    tmp_path, env, posted, capsys
):
    argv = ["submit", brief_file(tmp_path), "--profile", "metaphor", "--base", BASE, "--requires", "ghidra",
            "--serial-group", "geometry"]  # fmt: skip
    assert agent.main(argv, env) == 0
    job = posted[0]
    sha = job["input_sha256"]
    raw = (tmp_path / "out" / f"{sha}.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == sha
    doc = json.loads(raw)
    assert (doc["schema"], doc["profile"], doc["base_commit"], doc["text"]) == (
        "agent-brief-v1", "metaphor", BASE, "Fix the geometry tool.",
    )  # fmt: skip
    assert doc["requires"] == ["ghidra", "profile:metaphor"]
    assert job == {
        "job_id": f"agent-{sha[:20]}", "input_sha256": sha, "model": "claude-sonnet", "prompt_version": "agent-v1",
        "data_class": "derived", "transport": "tailnet", "requires": ["ghidra", "profile:metaphor"],
        "serial_group": "geometry",
    }  # fmt: skip
    assert "geometry tool" not in json.dumps(job)  # the text never goes to the broker
    assert capsys.readouterr().out.strip() == job["job_id"]


def test_two_submits_of_one_brief_are_two_jobs(tmp_path, env, posted):
    for _ in range(2):
        assert (
            agent.main(
                ["submit", brief_file(tmp_path), "--profile", "metaphor", "--base", BASE], env
            )
            == 0
        )
    assert posted[0]["job_id"] != posted[1]["job_id"]


@pytest.mark.parametrize(
    "extra",
    [["--base", "abc"], ["--base", BASE, "--profile", "Bad_Name"], ["--base", BASE, "--model", "gpt"],
     ["--base", BASE, "--requires", "has space"]],
)  # fmt: skip
def test_submit_refuses_bad_arguments(tmp_path, env, posted, extra):
    argv = ["submit", brief_file(tmp_path), "--profile", "metaphor", *extra]
    assert agent.main(argv, env) == 2
    assert posted == [] and not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "content", [b"", b"   \n", b"\xff\xfe not utf-8", b"x" * (1024 * 1024 + 1)]
)
def test_submit_refuses_a_bad_brief_file(tmp_path, env, posted, content):
    p = tmp_path / "brief.md"
    p.write_bytes(content)
    assert agent.main(["submit", str(p), "--profile", "metaphor", "--base", BASE], env) == 2
    assert posted == [] and not (tmp_path / "out").exists()


def test_submit_reports_a_refused_job(tmp_path, env, monkeypatch, capsys):
    monkeypatch.setattr(enqueue, "post_job_with_retries", lambda *a, **k: 422)
    assert (
        agent.main(["submit", brief_file(tmp_path), "--profile", "metaphor", "--base", BASE], env)
        == 1
    )
    assert "422" in capsys.readouterr().err


def handback(tmp_path, job_id, doc=None) -> str:
    raw = json.dumps(doc or {"schema": "agent-handback-v1", "job_id": job_id}).encode()
    (tmp_path / "in").mkdir(exist_ok=True)
    (tmp_path / "in" / f"{job_id}.json").write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def test_wait_polls_until_done_and_prints_the_hand_back(tmp_path, env, monkeypatch, capsys):
    sha = handback(tmp_path, "agent-1")
    asked = states(
        monkeypatch,
        {"job_id": "agent-1", "state": "queued", "attempts": 0},
        {"job_id": "agent-1", "state": "leased", "attempts": 1},
        {
            "job_id": "agent-1",
            "state": "done",
            "attempts": 1,
            "result_sha256": sha,
            "done_by": "laptop",
        },
    )
    slept = []
    assert agent.main(["wait", "agent-1", "--interval", "5"], env, sleep=slept.append) == 0
    assert slept == [5, 5] and all(sign is False for _, sign in asked)
    assert json.loads(capsys.readouterr().out)["job_id"] == "agent-1"


def test_wait_refuses_a_hand_back_that_does_not_match(tmp_path, env, monkeypatch, capsys):
    handback(tmp_path, "agent-1", {"report": "from a lost attempt"})
    states(
        monkeypatch,
        {
            "job_id": "agent-1",
            "state": "done",
            "attempts": 2,
            "result_sha256": "0" * 64,
            "done_by": "x",
        },
    )
    assert agent.main(["wait", "agent-1"], env, sleep=lambda s: None) == 1
    out = capsys.readouterr()
    assert "does not match" in out.err and "lost attempt" not in out.out + out.err


@pytest.mark.parametrize("state", ["dead", "cancelled", "unknown"])
def test_wait_ends_on_a_job_that_will_not_finish(env, monkeypatch, state):
    states(monkeypatch, {"job_id": "agent-1", "state": state, "attempts": 3})
    assert agent.main(["wait", "agent-1"], env, sleep=lambda s: None) == 1


def test_wait_gives_up_at_its_timeout(env, monkeypatch):
    states(monkeypatch, *[{"job_id": "agent-1", "state": "leased", "attempts": 1}] * 5)
    now = iter([0.0, 30.0, 61.0, 61.0])
    assert (
        agent.main(
            ["wait", "agent-1", "--timeout", "1"],
            env,
            sleep=lambda s: None,
            clock=lambda: next(now),
        )
        == 3
    )
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd broker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_fleet_agent.py`
Expected: FAIL (`ImportError: cannot import name 'agent' from 'fleet_broker'`).

- [ ] **Step 3: Implement**

`broker/src/fleet_broker/agent.py`:

```python
"""fleet-agent (ADR 0117): hand a Claude Code brief to a fleet worker, wait for its hand-back, send a follow-up.

    fleet-agent submit BRIEF --profile P --base COMMIT [--model claude-sonnet] [--requires NAME ...] [--serial-group G]
    fleet-agent wait JOB_ID [--interval SECONDS] [--timeout MINUTES]

The brief and the hand-back are `derived` text: they stay in this machine's outbox and inbox (FLEET_AGENT_OUTBOX,
FLEET_AGENT_INBOX; default under LOCALAPPDATA, never in a repo) and the worker copies them over the tailnet by SSH.
The broker gets the brief's hash, never its text, and records the hand-back's hash, which wait checks."""

import argparse
import hashlib
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

from . import enqueue, transfer
from .enqueue import UploadFailed

PROMPT_VERSION = "agent-v1"
BRIEF_SCHEMA = "agent-brief-v1"
MODELS = ("claude-sonnet", "claude-opus")
MAX_BRIEF_BYTES = 1024 * 1024
MAX_REQUIRES = 31  # the broker takes 32 names, one of them the profile
_COMMIT = re.compile(r"[0-9a-f]{40}")
_PROFILE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_NAME = re.compile(r"[A-Za-z0-9._:/+@-]{1,200}")  # the broker's Name (app.py NAME)


class Refused(Exception):
    """A refusal to report on one line; never holds the brief, the hand-back or the token."""


def folder(env: dict[str, str], name: str, leaf: str) -> Path:
    given = env.get(name, "").strip()
    if given:
        return Path(given)
    base = env.get("LOCALAPPDATA", "").strip() or str(Path.home() / ".local" / "share")
    return Path(base) / "fleet" / "agent" / leaf


def write_brief(outbox: Path, doc: dict) -> str:
    """Write the brief as <sha256>.json (atomically) and return the sha256: the job's input_sha256."""
    raw = json.dumps(doc, ensure_ascii=False, sort_keys=True).encode("utf-8")
    sha = hashlib.sha256(raw).hexdigest()
    outbox.mkdir(parents=True, exist_ok=True)
    tmp = outbox / f".{sha}.tmp"
    tmp.write_bytes(raw)
    os.replace(tmp, outbox / f"{sha}.json")
    return sha


def job_id_for(sha: str) -> str:
    return f"agent-{sha[:20]}"


def _post(env: dict[str, str], job: dict) -> None:
    base_url, token, allow_http = transfer.broker_from_env(env)
    status = enqueue.post_job_with_retries(base_url, token, job, allow_http)
    if status != 201:
        raise Refused(f"the broker answered {int(status)} to POST /jobs; the job is not queued")


def _state(env: dict[str, str], job_id: str) -> dict:
    base_url, token, allow_http = transfer.broker_from_env(env)
    return transfer.job_states(base_url, token, [job_id], sign=False, allow_http=allow_http)[0]


def read_handback(env: dict[str, str], job_id: str, sha: str) -> dict:
    path = folder(env, "FLEET_AGENT_INBOX", "inbox") / f"{job_id}.json"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise Refused(f"job {job_id} is done but its hand-back is not in the inbox") from None
    if hashlib.sha256(raw).hexdigest() != sha:
        raise Refused(
            f"the hand-back of job {job_id} in the inbox does not match the broker's hash"
        )
    return json.loads(raw)


def _read_brief(path: str) -> str:
    raw = Path(path).read_bytes()
    if len(raw) > MAX_BRIEF_BYTES:
        raise ValueError(f"the brief is over {MAX_BRIEF_BYTES} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("the brief is not UTF-8") from None
    if not text.strip():
        raise ValueError("the brief is empty")
    return text


def submit(a: argparse.Namespace, env: dict[str, str]) -> int:
    if not _COMMIT.fullmatch(a.base):
        raise ValueError("--base is a full 40-character commit id (git rev-parse origin/main)")
    if not _PROFILE.fullmatch(a.profile):
        raise ValueError("--profile is lowercase letters, digits and -")
    if a.model not in MODELS:
        raise ValueError(f"--model is one of {', '.join(MODELS)}")
    if len(a.requires) > MAX_REQUIRES or not all(_NAME.fullmatch(r) for r in a.requires):
        raise ValueError(
            f"--requires takes up to {MAX_REQUIRES} names of A-Z a-z 0-9 . _ : / + @ -"
        )
    if a.serial_group is not None and not _NAME.fullmatch(a.serial_group):
        raise ValueError("--serial-group is a name of A-Z a-z 0-9 . _ : / + @ -")
    text = _read_brief(a.brief)
    transfer.broker_from_env(env)  # a missing token stops us before anything is written
    requires = sorted({f"profile:{a.profile}", *a.requires})
    doc = {"schema": BRIEF_SCHEMA, "profile": a.profile, "base_commit": a.base, "requires": requires,
           "text": text, "nonce": secrets.token_hex(8)}  # fmt: skip
    sha = write_brief(folder(env, "FLEET_AGENT_OUTBOX", "outbox"), doc)
    job = {"job_id": job_id_for(sha), "input_sha256": sha, "model": a.model, "prompt_version": PROMPT_VERSION,
           "data_class": "derived", "transport": "tailnet", "requires": requires}  # fmt: skip
    if a.serial_group is not None:
        job["serial_group"] = a.serial_group
    _post(env, job)
    print(job["job_id"], flush=True)
    return 0


def wait(a: argparse.Namespace, env: dict[str, str], sleep, clock) -> int:
    deadline = clock() + a.timeout * 60 if a.timeout else None
    while True:
        st = _state(env, a.job_id)
        if st["state"] == "done":
            doc = read_handback(env, a.job_id, str(st.get("result_sha256") or ""))
            print(json.dumps(doc, indent=2, ensure_ascii=False), flush=True)
            return 0
        if st["state"] in ("dead", "cancelled", "unknown"):
            print(f"fleet-agent: job {a.job_id} is {st['state']}", file=sys.stderr)
            return 1
        if deadline is not None and clock() >= deadline:
            print(f"fleet-agent: job {a.job_id} is still {st['state']}", file=sys.stderr)
            return 3
        sleep(a.interval)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="fleet-agent", description="Run a Claude Code brief on a fleet worker."
    )
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("submit", help="queue a brief; prints the job id")
    s.add_argument("brief", help="a UTF-8 text file")
    s.add_argument("--profile", required=True, help="the worker's project profile, e.g. metaphor")
    s.add_argument("--base", required=True, help="the commit the worktree starts from (40 hex)")
    s.add_argument(
        "--model", default="claude-sonnet", help="claude-sonnet (default) or claude-opus"
    )
    s.add_argument(
        "--requires", nargs="*", default=[], help="requirement names, e.g. ghidra game:<16 hex>"
    )
    s.add_argument("--serial-group", help="at most one job of this group runs at a time")
    w = sub.add_parser("wait", help="block until the hand-back is back; prints it")
    w.add_argument("job_id")
    w.add_argument(
        "--interval", type=float, default=30.0, help="seconds between polls (default 30)"
    )
    w.add_argument("--timeout", type=float, help="give up after this many minutes (exit 3)")
    return p


def main(
    argv: list[str] | None = None,
    env: dict[str, str] | None = None,
    sleep=time.sleep,
    clock=time.monotonic,
) -> int:
    env = dict(os.environ) if env is None else env
    a = _parser().parse_args(argv)
    try:
        if a.command == "submit":
            return submit(a, env)
        return wait(a, env, sleep, clock)
    except Refused as e:
        print(f"fleet-agent: {e}", file=sys.stderr)
        return 1
    except (UploadFailed, transfer.TransferError) as e:
        print(f"fleet-agent: {e}", file=sys.stderr)
        return 1
    except (
        ValueError,
        OSError,
    ) as e:  # bad arguments, an unreadable brief; messages never hold the token
        print(f"fleet-agent: {e}", file=sys.stderr)
        return 2
```

`broker/pyproject.toml`, `[project.scripts]` gains `fleet-agent = "fleet_broker.agent:main"`. If
`uv run --locked` then complains the lock is stale, run `cd broker && uv lock` and commit `broker/uv.lock` too.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd broker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_fleet_agent.py`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add broker/src/fleet_broker/agent.py broker/pyproject.toml broker/tests/test_fleet_agent.py
git commit -m "feat(broker): fleet-agent submit and wait for agent jobs (ADR 0117)"
```

---

### Task 5: The agent runner core (worktree, claude, hand-back) and the end-to-end run

**Files:**
- Create: `worker/src/fleet_worker/agent/brief.py`, `profile.py`, `proc.py`, `worktree.py`, `github.py`, `runner.py`
- Modify: `worker/src/fleet_worker/cli.py:147-157` (RUNNERS, auto), `:226-251` (Config.agent_env), `:381-402` (build)
- Create: `worker/tests/fake_claude.py`, `worker/tests/agent_fixtures.py`
- Test: `worker/tests/test_agent_brief.py`, `test_agent_profile.py`, `test_agent_runner.py`, `test_cli_agent.py`

**Interfaces:**
- Consumes: `TailnetStore`, `FolderTailnet`, `scp_tailnet_from_env`, `SAFE_NAME` (Task 3); `Worker(..., tailnet_store=...)`,
  `JobFailed(..., pause_seconds=...)` (Task 3); `describe._LIMIT`, `describe.child_env` (`describe.py:20-29,62-65`);
  `render.runner._contain`, `_kill_tree`, `_LIVE`, `_LIVE_LOCK`, `WAIT_SLICE_SECONDS` (`render/runner.py:103-230`).
- Produces:
  - `brief.parse_brief(raw: bytes) -> Brief`; `Brief(profile, requires=(), base_commit=None, text=None, follow_up_of=None, message=None)`;
    `BadBrief(code)` with `.code`; `BRIEF_SCHEMA = "agent-brief-v1"`.
  - `profile.load_profiles(path: Path) -> dict[str, Profile]`; `Profile(name, repo, worktrees, claude_config_dir, claude=("claude",), hooks_path=None, check="", handback_checks=(), time_limit_minutes=120.0, usage_pause_minutes=60.0)`
    with `.hold -> "profile:<name>"`; `BadProfiles(ValueError)`.
  - `proc.run_command(cmd, stdin_text, cwd, env, seconds) -> Ran(returncode, stdout, stderr, timed_out)`.
  - `worktree.add(repo, root, job_id, base, hooks_path) -> tuple[Path, str]`; `worktree.head(path) -> str`;
    `worktree.Registry(path)` with `get(job_id)`, `put(job_id, **fields)`, `drop(job_ids)`, `items()`.
  - `github.gh_pr(worktree: Path) -> dict | None` (`{"number", "url", "auto_merge"}`).
  - `runner.make_agent(profiles, *, pr_lookup=gh_pr, worker_name=None, clock=time.monotonic) -> Runner` with
    `prompt_versions={"agent-v1"}`, `models={"claude-sonnet", "claude-opus"}`, `wants_input=True`,
    `holds={"profile:<name>", ...}`; `runner.agent_env(profile) -> dict`; `runner.run_checks(profile, cwd) -> tuple[bool, str]`;
    `PROMPT_VERSION`, `MODEL_ALIASES`, `HANDBACK_SCHEMA`.
  - `cli.RUNNERS["agent"]`; `cli.EXPLICIT_ONLY = {"agent"}`; `Config.agent_env: dict[str, str]`.

- [ ] **Step 1: Write the fake claude and the fixtures**

`worker/tests/fake_claude.py`:

```python
"""A stand-in for `claude -p` in the agent runner's tests. Acts out FAKE_CLAUDE_MODE:

  ok               commit a file, write .stamp, answer success
  denied-call      as ok, plus a permission denial in the result and in denied_calls
  no-stamp         as ok but never writes .stamp
  stamp-on-resume  writes .stamp only when resumed (--resume)
  usage-limit      an error result naming the usage limit, exit 1
  usage-limit-once as usage-limit when started with --session-id; as ok when resumed (--resume)
  crash            exit 3, nothing on stdout
  hang             sleep for 10 minutes

With FAKE_CLAUDE_RECORD set, appends one JSON line per call: args, stdin, cwd, CLAUDE_CONFIG_DIR and the names of any
FLEET_* variables it can see."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

args = sys.argv[1:]
prompt = sys.stdin.read()
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
record = os.environ.get("FAKE_CLAUDE_RECORD")
if record:
    with open(record, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "args": args, "stdin": prompt, "cwd": os.getcwd(), "config_dir": os.environ.get("CLAUDE_CONFIG_DIR"),
            "fleet_env": sorted(k for k in os.environ if k.upper().startswith("FLEET_")),
        }) + "\n")  # fmt: skip


def flag(name):
    return args[args.index(name) + 1] if name in args else None


session = flag("--session-id") or flag("--resume")
resumed = "--resume" in args
if mode == "crash":
    sys.exit(3)
if mode == "hang":
    time.sleep(600)
    sys.exit(0)
if mode == "usage-limit-once":
    mode = "ok" if resumed else "usage-limit"
if mode == "usage-limit":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                      "result": "Claude AI usage limit reached", "session_id": session}))  # fmt: skip
    sys.exit(1)
n = len(list(Path(".").glob("agent-*.txt")))
Path(f"agent-{n}.txt").write_text("work\n", encoding="utf-8")
if mode in ("ok", "denied-call") or (mode == "stamp-on-resume" and resumed):
    Path(".stamp").write_text("stamped\n", encoding="utf-8")
subprocess.run(["git", "add", "-A"], check=True)
subprocess.run(["git", "commit", "-q", "-m", "feat: fake agent work"], check=True)
denied = mode == "denied-call"
print(json.dumps({
    "type": "result", "subtype": "success", "is_error": False, "result": "done", "session_id": session,
    "structured_output": {
        "check": {"passed": True, "summary": "all green"},
        "denied_calls": ["Bash: start the game (denied)"] if denied else [],
        "report": "did the work",
    },
    "permission_denials": [{"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {}}] if denied else [],
}))  # fmt: skip
```

`worker/tests/agent_fixtures.py`:

```python
"""A throwaway git repo, a profile file and briefs for the agent runner's tests (ADR 0117)."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

FAKE_CLAUDE = Path(__file__).with_name("fake_claude.py")
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
}  # fmt: skip
STAMP_CHECK = [
    sys.executable,
    "-c",
    "import pathlib, sys; sys.exit(0 if pathlib.Path('.stamp').exists() else 1)",
]


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def make_repo(root: Path) -> tuple[Path, str]:
    repo = root / "repo"
    repo.mkdir()
    git("init", "-q", "-b", "main", cwd=repo)
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    return repo, git("rev-parse", "HEAD", cwd=repo)


def write_profiles(path: Path, repo: Path, root: Path, **over) -> Path:
    prof = {
        "repo": str(repo), "worktrees": str(root / "wt"), "claude_config_dir": str(root / "cfg"),
        "claude": [sys.executable, str(FAKE_CLAUDE)], "hooks_path": "githooks", "check": "scripts/check.sh full",
        "handback_checks": [STAMP_CHECK], "time_limit_minutes": 5,
    } | over  # fmt: skip
    path.write_text(json.dumps({"profiles": {"demo": prof}}), encoding="utf-8")
    return path


def brief_bytes(
    base: str, text: str = "do the thing", requires=("profile:demo",), **extra
) -> bytes:
    doc = {"schema": "agent-brief-v1", "profile": "demo", "base_commit": base, "requires": list(requires),
           "text": text, "nonce": "0" * 16, **extra}  # fmt: skip
    return json.dumps(doc).encode("utf-8")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
```

- [ ] **Step 2: Write the failing tests**

`worker/tests/test_agent_brief.py`:

```python
import json

import pytest
from agent_fixtures import brief_bytes
from fleet_worker.agent.brief import BadBrief, parse_brief

BASE = "c" * 40


def test_a_brief_parses():
    b = parse_brief(brief_bytes(BASE, requires=("profile:demo", "ghidra")))
    assert (b.profile, b.base_commit, b.text, b.requires) == (
        "demo",
        BASE,
        "do the thing",
        ("profile:demo", "ghidra"),
    )
    assert b.follow_up_of is None


@pytest.mark.parametrize(
    "raw, code",
    [
        (b"\xff", "not_json"),
        (b"[]", "schema"),
        (json.dumps({"schema": "agent-brief-v2"}).encode(), "schema"),
        (brief_bytes(BASE).replace(b'"demo"', b'"Demo!"'), "profile"),
        (brief_bytes("abc"), "base_commit"),
        (brief_bytes(BASE, text="  "), "text"),
        (brief_bytes(BASE, requires=(1,)), "requires"),
    ],
)
def test_a_bad_brief_names_what_is_wrong(raw, code):
    with pytest.raises(BadBrief) as e:
        parse_brief(raw)
    assert e.value.code == code
```

`worker/tests/test_agent_profile.py`:

```python
import json
import sys
from pathlib import Path

import pytest
from agent_fixtures import write_profiles
from fleet_worker.agent.profile import BadProfiles, load_profiles


def test_a_profile_file_loads(tmp_path):
    p = load_profiles(write_profiles(tmp_path / "p.json", tmp_path / "repo", tmp_path))["demo"]
    assert p.repo == tmp_path / "repo" and p.worktrees == tmp_path / "wt"
    assert p.claude[0] == sys.executable and p.hooks_path == "githooks"
    assert p.time_limit_minutes == 5 and p.usage_pause_minutes == 60 and p.hold == "profile:demo"


@pytest.mark.parametrize(
    "doc, match",
    [
        ({}, "profiles"),
        ({"profiles": {"Bad Name": {}}}, "profile name"),
        ({"profiles": {"demo": {"repo": "r", "worktrees": "w"}}}, "missing"),
        ({"profiles": {"demo": {"repo": "r", "worktrees": "w", "claude_config_dir": "c", "colour": 1}}}, "unknown"),
        ({"profiles": {"demo": {"repo": "r", "worktrees": "w", "claude_config_dir": "c", "claude": []}}}, "claude"),
        ({"profiles": {"demo": {"repo": "r", "worktrees": "w", "claude_config_dir": "c", "time_limit_minutes": 0}}},
         "time_limit_minutes"),
    ],
)  # fmt: skip
def test_a_bad_profile_file_is_refused(tmp_path, doc, match):
    path = tmp_path / "p.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(BadProfiles, match=match):
        load_profiles(path)


def test_an_unreadable_profile_file_is_refused(tmp_path):
    with pytest.raises(BadProfiles, match="cannot read"):
        load_profiles(Path(tmp_path / "missing.json"))
```

`worker/tests/test_agent_runner.py`:

```python
"""The agent runner (agent-v1, ADR 0117) against a fake `claude` and a throwaway git repo."""

import json
import subprocess
import time
import uuid

import pytest
from agent_fixtures import GIT_ENV, brief_bytes, git, make_repo, sha, write_profiles
from fakes import DeclaringBroker, FakeClock, FakeStore
from fleet_worker.agent.profile import load_profiles
from fleet_worker.agent import runner as agent_runner
from fleet_worker.agent.runner import make_agent
from fleet_worker.agent.tailnet import FolderTailnet, TailnetStore
from fleet_worker.loop import JobFailed, Worker
from fleet_worker.protocol import Job, Lease

PR = {"number": 7, "url": "https://github.invalid/o/r/pull/7", "auto_merge": True}


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "calls.jsonl"))
    monkeypatch.setenv("FLEET_WORKER_TOKEN", "not-for-the-agent-0123456789abcdef")
    return tmp_path


def make_runner(
    tmp_path, monkeypatch, mode="ok", **profile
):  # not `setup`: pytest reserves that name
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    repo, base = make_repo(tmp_path)
    profiles = load_profiles(write_profiles(tmp_path / "profiles.json", repo, tmp_path, **profile))
    return make_agent(profiles, pr_lookup=lambda wt: PR, worker_name="laptop"), repo, base


def run(runner, raw: bytes, job_id="agent-0123", model="claude-sonnet"):
    def fetch(dest):
        dest.write_bytes(raw)

    return json.loads(
        runner(Job(job_id, sha(raw), model, "agent-v1"), lambda: None, fetch_input=fetch)
    )


def calls(tmp_path):
    return [
        json.loads(line)
        for line in (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    ]


def test_a_brief_runs_in_its_own_worktree_and_hands_back(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch)
    hb = run(runner, brief_bytes(base))
    wt = env / "wt" / "agent-0123"
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=wt) == "agent/agent-0123"
    assert hb == {
        "schema": "agent-handback-v1", "job_id": "agent-0123", "follow_up_of": None, "profile": "demo",
        "model": "claude-sonnet", "pr": {"number": 7, "url": PR["url"]}, "head_commit": git("rev-parse", "HEAD", cwd=wt),
        "auto_merge": True, "check": {"passed": True, "summary": "all green"},
        "stamp": {"needed": False, "stamped": True, "resumes": 0}, "denied_calls": [], "denied_tools": [],
        "report": "did the work", "session_id": hb["session_id"], "worker": "laptop",
    }  # fmt: skip
    uuid.UUID(hb["session_id"])
    assert hb["head_commit"] != base  # the agent's commit is on the worktree's branch


def test_claude_gets_auto_mode_the_alias_the_config_dir_and_no_fleet_variables(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch)
    hb = run(runner, brief_bytes(base, text="THE BRIEF TEXT"), model="claude-opus")
    (call,) = calls(env)
    args = call["args"]
    assert args[:8] == [
        "-p",
        "--permission-mode",
        "auto",
        "--model",
        "opus",
        "--output-format",
        "json",
        "--json-schema",
    ]
    assert args[args.index("--session-id") + 1] == hb["session_id"]
    assert call["config_dir"] == str(env / "cfg")
    assert call["fleet_env"] == []  # the worker token never reaches the agent
    assert "THE BRIEF TEXT" in call["stdin"] and "THE BRIEF TEXT" not in json.dumps(args)
    assert call["cwd"] == str(env / "wt" / "agent-0123")


def test_the_worktree_alone_gets_the_profiles_hooks_path(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base))
    assert (
        git("config", "--worktree", "--get", "core.hooksPath", cwd=env / "wt" / "agent-0123")
        == "githooks"
    )
    with pytest.raises(subprocess.CalledProcessError):
        git("config", "--get", "core.hooksPath", cwd=repo)  # exit 1: not set for the main checkout


def test_a_denied_call_is_listed_in_the_hand_back(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, mode="denied-call")
    hb = run(runner, brief_bytes(base))
    assert hb["denied_calls"] == ["Bash: start the game (denied)"] and hb["denied_tools"] == [
        "Bash"
    ]


def test_a_usage_limit_waits_then_resumes_the_same_session(env, monkeypatch):
    # the fake hits the limit once, then succeeds on `--resume` (mode "usage-limit-once")
    runner, repo, base = make_runner(
        env, monkeypatch, mode="usage-limit-once", usage_pause_minutes=30
    )
    slept = []
    monkeypatch.setattr(agent_runner, "_sleep", slept.append)
    hb = run(runner, brief_bytes(base))
    assert (
        slept == [1800] and hb["pr"]["number"] == 7
    )  # no JobFailed: the lease was held, no attempt spent
    first, second = (c["args"] for c in calls(env))
    assert (
        second[second.index("--resume") + 1]
        == first[first.index("--session-id") + 1]
        == hb["session_id"]
    )


def test_a_usage_limit_past_the_max_wait_fails_retryable_with_the_pause(env, monkeypatch):
    runner, repo, base = make_runner(
        env, monkeypatch, mode="usage-limit", usage_pause_minutes=30, usage_max_wait_minutes=60
    )
    slept = []
    monkeypatch.setattr(agent_runner, "_sleep", slept.append)
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base))
    assert slept == [1800, 1800]
    assert (e.value.reason, e.value.detail, e.value.retryable, e.value.pause_seconds) == (
        "model_error", "usage limit", True, 1800,
    )  # fmt: skip


def test_a_crash_fails_retryable_with_its_exit_code(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, mode="crash")
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base))
    assert (e.value.reason, e.value.detail, e.value.retryable) == (
        "model_error",
        "claude exit 3",
        True,
    )


def test_the_time_limit_kills_claude(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, mode="hang", time_limit_minutes=0.02)
    started = time.monotonic()
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base))
    assert e.value.reason == "timeout" and time.monotonic() - started < 30


def test_a_failed_hand_back_check_fails_the_job(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, mode="no-stamp")
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base))
    assert (e.value.reason, e.value.retryable) == ("bad_output", False)


def test_a_rerun_keeps_the_old_branch(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base))
    run(runner, brief_bytes(base))
    assert (env / "wt" / "agent-0123-2").is_dir()
    branches = git(
        "for-each-ref", "--format=%(refname:short)", "refs/heads/agent/", cwd=repo
    ).split()
    assert branches == ["agent/agent-0123", "agent/agent-0123-2"]


@pytest.mark.parametrize("job_id", ["../x", "a/b", "a:b"])
def test_an_unsafe_job_id_is_bad_input(env, monkeypatch, job_id):
    runner, repo, base = make_runner(env, monkeypatch)
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base), job_id=job_id)
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert not (env / "wt").exists()


@pytest.mark.parametrize(
    "raw_of, detail",
    [
        (lambda base: b"not json", "brief: not_json"),
        (
            lambda base: brief_bytes(base).replace(b'"demo"', b'"other"'),
            "brief names a profile this worker lacks",
        ),
        (lambda base: brief_bytes("d" * 40), "base commit not found"),
    ],
)
def test_a_brief_this_worker_cannot_run_is_bad_input(env, monkeypatch, raw_of, detail):
    runner, repo, base = make_runner(env, monkeypatch)
    with pytest.raises(JobFailed) as e:
        run(runner, raw_of(base))
    assert (e.value.reason, e.value.detail, e.value.retryable) == ("bad_input", detail, False)


def test_the_runner_declares_what_the_broker_matches_on(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch)
    assert runner.prompt_versions == frozenset({"agent-v1"})
    assert runner.models == frozenset({"claude-sonnet", "claude-opus"})
    assert runner.holds == frozenset({"profile:demo"}) and runner.wants_input is True


def test_end_to_end_through_the_worker_loop(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch)
    raw = brief_bytes(base)
    (env / "out").mkdir()
    (env / "out" / f"{sha(raw)}.json").write_bytes(raw)
    clock = FakeClock()
    lease = Lease(
        Job("agent-0123", sha(raw), "claude-sonnet", "agent-v1"),
        "tok",
        600,
        clock(),
        transport="tailnet",
    )
    broker = DeclaringBroker([lease], clock)
    tailnet = FolderTailnet(env / "out", env / "in")
    w = Worker(
        broker, FakeStore(), runner, clock=clock, tailnet_store=lambda l: TailnetStore(l, tailnet)
    )
    assert w.run_once() == "ran"
    out = (env / "in" / "agent-0123.json").read_bytes()
    assert json.loads(out)["job_id"] == "agent-0123"
    assert broker.declared_completions[0][2] == (sha(out), len(out))
```

`worker/tests/test_cli_agent.py`:

```python
import json

import pytest
from agent_fixtures import make_repo, write_profiles
from fleet_worker import cli

ENV = {
    "FLEET_BROKER_URL": "http://127.0.0.1:8000",
    "FLEET_WORKER_TOKEN": "t" * 40,
    "FLEET_RUNNER": "agent",
}
# build() makes FLEET_RESULTS_DIR (default ./results); every test that builds passes one under tmp_path


def test_auto_never_offers_the_agent_runner():
    assert "agent" in cli.RUNNERS and "agent" not in cli.runner_names("auto")


def test_the_agent_runner_needs_a_profile_file():
    with pytest.raises(SystemExit, match="FLEET_AGENT_PROFILES"):
        cli.build_runner(cli.Config(ENV))


def test_a_bad_profile_file_stops_the_worker(tmp_path):
    (tmp_path / "p.json").write_text(json.dumps({"profiles": {}}), encoding="utf-8")
    with pytest.raises(SystemExit, match="profiles"):
        cli.build_runner(cli.Config(ENV | {"FLEET_AGENT_PROFILES": str(tmp_path / "p.json")}))


def test_an_agent_worker_reports_its_holds_and_has_a_tailnet_store(tmp_path):
    repo, _ = make_repo(tmp_path)
    profiles = write_profiles(tmp_path / "p.json", repo, tmp_path)
    env = ENV | {"FLEET_AGENT_PROFILES": str(profiles), "FLEET_AGENT_SUBMITTER": "desktop",
                 "FLEET_RESULTS_DIR": str(tmp_path / "results")}  # fmt: skip
    worker, clients = cli.build(cli.Config(env))
    with clients:
        assert worker.broker.holds == ["profile:demo"]
        assert worker.tailnet_store is not None
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `cd worker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_agent_brief.py tests/test_agent_profile.py tests/test_agent_runner.py tests/test_cli_agent.py`
Expected: FAIL (`ModuleNotFoundError: No module named 'fleet_worker.agent.brief'`).

- [ ] **Step 4: Implement `brief.py` and `profile.py`**

`worker/src/fleet_worker/agent/brief.py`:

```python
"""The brief file (ADR 0117), written by `fleet-agent submit` (fleet_broker.agent) as <sha256>.json in the
submitter's outbox. Its text is `derived`: a BadBrief names the field that is wrong, never its value."""

import json
import re
from dataclasses import dataclass

BRIEF_SCHEMA = "agent-brief-v1"
_COMMIT = re.compile(r"[0-9a-f]{40}")
_PROFILE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


class BadBrief(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Brief:
    profile: str
    requires: tuple[str, ...] = ()
    base_commit: str | None = None
    text: str | None = None
    follow_up_of: str | None = None
    message: str | None = None


def parse_brief(raw: bytes) -> Brief:
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise BadBrief("not_json") from None
    if not isinstance(doc, dict) or doc.get("schema") != BRIEF_SCHEMA:
        raise BadBrief("schema")
    profile = doc.get("profile")
    if not (isinstance(profile, str) and _PROFILE.fullmatch(profile)):
        raise BadBrief("profile")
    base, text, req = doc.get("base_commit"), doc.get("text"), doc.get("requires", [])
    if not (isinstance(base, str) and _COMMIT.fullmatch(base)):
        raise BadBrief("base_commit")
    if not (isinstance(text, str) and text.strip()):
        raise BadBrief("text")
    if not (isinstance(req, list) and all(isinstance(r, str) for r in req)):
        raise BadBrief("requires")
    return Brief(profile, tuple(req), base, text)
```

`worker/src/fleet_worker/agent/profile.py`:

```python
"""Project profiles (ADR 0117, GLOSSARY "Project profile"): one JSON file on the worker, named by
FLEET_AGENT_PROFILES, never committed (it holds this machine's paths). A second project adds a profile; the worker
code does not change.

    {"profiles": {"metaphor": {"repo": "...", "worktrees": "...", "claude_config_dir": "...", "claude": ["claude"],
      "hooks_path": "...", "check": "scripts/check.sh full", "handback_checks": [["bash", "..."]],
      "time_limit_minutes": 120, "usage_pause_minutes": 60, "usage_max_wait_minutes": 360}}}"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_REQUIRED = {"repo", "worktrees", "claude_config_dir"}
_KEYS = _REQUIRED | {
    "claude",
    "hooks_path",
    "check",
    "handback_checks",
    "time_limit_minutes",
    "usage_pause_minutes",
    "usage_max_wait_minutes",
}


class BadProfiles(ValueError):
    pass


@dataclass(frozen=True)
class Profile:
    name: str
    repo: Path
    worktrees: Path  # where this profile's job worktrees and registry.json live
    claude_config_dir: (
        Path  # CLAUDE_CONFIG_DIR for the agent: the project's own config, built by its setup script
    )
    claude: tuple[str, ...] = ("claude",)
    hooks_path: str | None = None  # core.hooksPath for each new worktree
    check: str = ""  # the project's full check, named to the agent in its instructions
    handback_checks: tuple[
        tuple[str, ...], ...
    ] = ()  # run by the worker after the agent ends; exit 0 = pass
    time_limit_minutes: float = 120.0
    usage_pause_minutes: float = 60.0  # wait between tries at the usage limit (lease held)
    usage_max_wait_minutes: float = (
        360.0  # past this, the job fails retryable and the worker pauses
    )

    @property
    def hold(self) -> str:
        return f"profile:{self.name}"


def _strs(value, what: str) -> tuple[str, ...]:
    if not (isinstance(value, list) and value and all(isinstance(x, str) and x for x in value)):
        raise BadProfiles(f"{what} is a non-empty list of strings")
    return tuple(value)


def _positive(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        raise BadProfiles(f"{what} is a positive number")
    return float(value)


def load_profiles(path: Path) -> dict[str, Profile]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BadProfiles(f"{Path(path).name}: cannot read ({type(e).__name__})") from None
    profiles = doc.get("profiles") if isinstance(doc, dict) else None
    if not isinstance(profiles, dict) or not profiles:
        raise BadProfiles('the file needs a non-empty "profiles" object')
    out: dict[str, Profile] = {}
    for name, p in profiles.items():
        if not (isinstance(name, str) and _NAME.fullmatch(name)):
            raise BadProfiles(f"profile name {name!r}: lowercase letters, digits and -")
        if not isinstance(p, dict):
            raise BadProfiles(f"profile {name}: an object")
        if unknown := sorted(set(p) - _KEYS):
            raise BadProfiles(f"profile {name}: unknown keys {unknown}")
        if missing := sorted(_REQUIRED - set(p)):
            raise BadProfiles(f"profile {name}: missing {missing}")
        hooks = p.get("hooks_path")
        if hooks is not None and not (isinstance(hooks, str) and hooks):
            raise BadProfiles(f"profile {name}: hooks_path is a non-empty string")
        out[name] = Profile(
            name=name,
            repo=Path(p["repo"]),
            worktrees=Path(p["worktrees"]),
            claude_config_dir=Path(p["claude_config_dir"]),
            claude=_strs(p.get("claude", ["claude"]), f"profile {name}: claude"),
            hooks_path=hooks,
            check=str(p.get("check", "")),
            handback_checks=tuple(
                _strs(c, f"profile {name}: a hand-back check") for c in p.get("handback_checks", [])
            ),
            time_limit_minutes=_positive(
                p.get("time_limit_minutes", 120), f"profile {name}: time_limit_minutes"
            ),
            usage_pause_minutes=_positive(
                p.get("usage_pause_minutes", 60), f"profile {name}: usage_pause_minutes"
            ),
            usage_max_wait_minutes=_positive(
                p.get("usage_max_wait_minutes", 360), f"profile {name}: usage_max_wait_minutes"
            ),
        )
    return out
```

- [ ] **Step 5: Implement `proc.py`, `worktree.py`, `github.py`**

`worker/src/fleet_worker/agent/proc.py`:

```python
"""Long-lived subprocesses of the agent runner (claude, the hand-back checks, local builds): their own process group,
inside the worker's Job Object on Windows, killed as a tree at their time limit or when the worker exits now. The
render runner's machinery (ADR 0094), so cli.Stopper's exit-now path stops these too. Their output is `derived`:
returned to the caller, never logged."""

import os
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ..render.runner import _LIVE, _LIVE_LOCK, WAIT_SLICE_SECONDS, _contain, _kill_tree

DRAIN_SECONDS = 10.0  # after a kill, how long to wait for pipes a grandchild may still hold


@dataclass(frozen=True)
class Ran:
    returncode: int | None  # None: killed at the time limit
    stdout: str
    stderr: str
    timed_out: bool


def _group() -> dict:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def run_command(
    cmd: Sequence[str], stdin_text: str, cwd: Path, env: dict[str, str], seconds: float
) -> Ran:
    proc = subprocess.Popen(
        list(cmd), cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", **_group(),
    )  # fmt: skip
    _contain(proc)

    def stop() -> None:
        if proc.poll() is None:
            _kill_tree(proc)

    with _LIVE_LOCK:
        _LIVE[proc] = stop
    deadline = time.monotonic() + seconds
    pending: str | None = stdin_text  # communicate() takes the input on its first call only
    try:
        while True:
            left = deadline - time.monotonic()
            try:
                out, err = proc.communicate(
                    pending, timeout=max(0.0, min(WAIT_SLICE_SECONDS, left))
                )
                return Ran(proc.returncode, out or "", err or "", False)
            except subprocess.TimeoutExpired:
                pending = None
                if time.monotonic() >= deadline:
                    _kill_tree(proc)
                    try:
                        out, err = proc.communicate(timeout=DRAIN_SECONDS)
                    except subprocess.TimeoutExpired:
                        out, err = "", ""
                    return Ran(None, out or "", err or "", True)
    finally:
        if proc.poll() is None:
            _kill_tree(proc)
            proc.wait()
        with _LIVE_LOCK:
            _LIVE.pop(proc, None)
```

`worker/src/fleet_worker/agent/worktree.py`:

```python
"""Worktrees for agent jobs (ADR 0117): one per job, at the job's base commit, on branch agent/<job id>; a rerun of
the same job gets agent/<job id>-2 and so on, so an old branch is never overwritten. The registry (registry.json beside
the worktrees) maps each job id to its worktree, branch, session and PR, so a follow-up resumes the same session in
the same worktree. It names paths on this machine and never leaves it. One job at a time per worker: no locking."""

import json
import os
import subprocess
from pathlib import Path

from ..loop import JobFailed


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=600,
    )


def has_commit(repo: Path, rev: str) -> bool:
    return _git("-C", str(repo), "cat-file", "-e", f"{rev}^{{commit}}").returncode == 0


def _branch_exists(repo: Path, branch: str) -> bool:
    return (
        _git("-C", str(repo), "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode
        == 0
    )


def add(repo: Path, root: Path, job_id: str, base: str, hooks_path: str | None) -> tuple[Path, str]:
    """A new worktree for the job at `base`; (its path, its branch). Fetches origin once if `base` is unknown."""
    if not has_commit(repo, base):
        _git("-C", str(repo), "fetch", "--quiet", "origin")
        if not has_commit(repo, base):
            raise JobFailed("bad_input", "base commit not found", retryable=False)
    root.mkdir(parents=True, exist_ok=True)
    n, branch, path = 1, f"agent/{job_id}", root / job_id
    while _branch_exists(repo, branch) or path.exists():
        n += 1
        branch, path = f"agent/{job_id}-{n}", root / f"{job_id}-{n}"
    made = _git("-C", str(repo), "worktree", "add", "--quiet", "-b", branch, str(path), base)
    if made.returncode != 0:
        raise JobFailed("model_error", f"git worktree add exit {made.returncode}", retryable=True)
    if hooks_path:
        # --worktree: this worktree's own config, so the main checkout keeps its hooks
        _git("-C", str(repo), "config", "extensions.worktreeConfig", "true")
        set_hooks = _git("-C", str(path), "config", "--worktree", "core.hooksPath", hooks_path)
        if set_hooks.returncode != 0:
            raise JobFailed(
                "model_error",
                f"git config core.hooksPath exit {set_hooks.returncode}",
                retryable=True,
            )
    return path, branch


def head(path: Path) -> str:
    r = _git("-C", str(path), "rev-parse", "HEAD")
    return r.stdout.strip() if r.returncode == 0 else ""


def remove(repo: Path, path: Path) -> bool:
    """Remove a worktree; its branch stays."""
    return _git("-C", str(repo), "worktree", "remove", "--force", str(path)).returncode == 0


class Registry:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _read(self) -> dict[str, dict]:
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        return doc if isinstance(doc, dict) else {}

    def _write(self, doc: dict[str, dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self, job_id: str) -> dict | None:
        return self._read().get(job_id)

    def put(self, job_id: str, **fields) -> None:
        doc = self._read()
        doc[job_id] = {**doc.get(job_id, {}), **fields}
        self._write(doc)

    def drop(self, job_ids) -> None:
        doc = self._read()
        for j in job_ids:
            doc.pop(j, None)
        self._write(doc)

    def items(self) -> list[tuple[str, dict]]:
        return list(self._read().items())
```

`worker/src/fleet_worker/agent/github.py`:

```python
"""What gh says about an agent's PR (ADR 0117). Any failure (no PR, gh missing, offline) is None: the hand-back says
"no PR" rather than the job failing after the work is done."""

import json
import subprocess
from pathlib import Path


def _gh(args: list[str], cwd: Path) -> dict | None:
    try:
        r = subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", check=False, timeout=60)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    try:
        doc = json.loads(r.stdout)
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


def gh_pr(worktree: Path) -> dict | None:
    """The PR of the worktree's branch: {"number", "url", "auto_merge"}, or None."""
    d = _gh(["pr", "view", "--json", "number,url,autoMergeRequest"], worktree)
    if d is None or not isinstance(d.get("number"), int) or not isinstance(d.get("url"), str):
        return None
    return {
        "number": d["number"],
        "url": d["url"],
        "auto_merge": d.get("autoMergeRequest") is not None,
    }


def gh_pr_state(worktree: Path, number: int) -> str | None:
    """OPEN, MERGED or CLOSED, or None when gh cannot say."""
    d = _gh(["pr", "view", str(number), "--json", "state"], worktree)
    state = d.get("state") if d else None
    return state if isinstance(state, str) else None
```

- [ ] **Step 6: Implement `runner.py`**

`worker/src/fleet_worker/agent/runner.py`:

```python
"""The agent runner (agent-v1, ADR 0117): a Claude Code brief run headless in its own worktree.

Per job: fetch the brief (the tailnet store checks its hash), make a worktree at the base commit on agent/<job id>
with the profile's git hooks path, run `claude -p --permission-mode auto` there with the profile's Claude config and
none of the worker's FLEET_* variables, run the profile's hand-back checks, and return the hand-back JSON. A denied
call returns to the agent as an error; it lists it, and claude's own permission_denials are listed too. The brief,
claude's output and the hand-back are `derived`: never logged; /fail gets codes and counts only."""

import json
import logging
import shutil
import socket
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from ..describe import _LIMIT, child_env
from ..loop import JobFailed, Runner
from ..protocol import Job
from . import worktree
from .brief import BadBrief, Brief, parse_brief
from .github import gh_pr
from .proc import run_command
from .profile import Profile
from .tailnet import SAFE_NAME

log = logging.getLogger(__name__)

PROMPT_VERSION = "agent-v1"
MODEL_ALIASES = {
    "claude-sonnet": "sonnet",
    "claude-opus": "opus",
}  # `claude --model` takes the aliases
HANDBACK_SCHEMA = "agent-handback-v1"
CHECK_SECONDS = 1800.0
CHECK_OUTPUT_CHARS = 4000  # per failed check, what a resume shows the agent
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "check": {
            "type": "object",
            "properties": {"passed": {"type": "boolean"}, "summary": {"type": "string"}},
            "required": ["passed", "summary"],
        },
        "denied_calls": {"type": "array", "items": {"type": "string"}},
        "report": {"type": "string"},
    },
    "required": ["check", "denied_calls", "report"],
}
PREAMBLE = (
    "You are running headless as a fleet agent job, in a git worktree on branch {branch}. Work as a worktree "
    "subagent of the project's main session would: commit, run `{check}`, and open the PR the project's way. A "
    "denied tool call comes back to you as an error: adapt, and list each one in denied_calls. Your final answer "
    "fills the JSON schema you were given: whether the check passed and a one-line summary, the denied calls, and "
    "your report.\n\n"
)


def agent_env(profile: Profile) -> dict[str, str]:
    """The subscription sign-in only (describe.child_env) and none of the worker's FLEET_* variables: the agent runs
    code, and the worker token must not be in reach."""
    env = {k: v for k, v in child_env().items() if not k.upper().startswith("FLEET_")}
    env["CLAUDE_CONFIG_DIR"] = str(profile.claude_config_dir)
    return env


def _left(deadline: float, clock: Callable[[], float]) -> float:
    left = deadline - clock()
    if left <= 0:
        raise JobFailed("timeout", "time limit", retryable=True)
    return left


def _result(stdout: str) -> dict | None:
    """The `--output-format json` result object: the last line that parses as one."""
    doc = None
    for line in stdout.split("\n"):
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict) and ev.get("type") == "result":
            doc = ev
    return doc


CONTINUE_NOTE = "The usage limit has reset. Continue the task from where you stopped."
_sleep = (
    time.sleep
)  # tests replace it; the worker's heartbeat thread renews the lease while this sleeps


class _UsageLimit(Exception):
    pass


def _claude_once(
    profile: Profile, model: str, session: str, cwd: Path, prompt: str, seconds: float, resume: bool
) -> dict:
    exe = shutil.which(profile.claude[0])
    if exe is None:
        raise JobFailed("model_error", "claude is not on PATH", retryable=False)
    cmd = [exe, *profile.claude[1:], "-p", "--permission-mode", "auto", "--model", MODEL_ALIASES[model],
           "--output-format", "json", "--json-schema", json.dumps(ANSWER_SCHEMA)]  # fmt: skip
    cmd += ["--resume", session] if resume else ["--session-id", session]
    ran = run_command(cmd, prompt, cwd, agent_env(profile), seconds)
    if ran.timed_out:
        raise JobFailed("timeout", "time limit", retryable=True)
    doc = _result(ran.stdout)
    if doc is None or doc.get("is_error") or doc.get("subtype") != "success":
        said = f"{doc.get('result', '') if isinstance(doc, dict) else ''}\n{ran.stderr}"
        if _LIMIT.search(said):
            raise _UsageLimit()
        raise JobFailed("model_error", f"claude exit {ran.returncode}", retryable=True)
    return doc


def _claude(
    profile: Profile, model: str, session: str, cwd: Path, prompt: str, seconds: float, resume: bool
) -> dict:
    """Spec failure table: at the usage limit the job keeps its lease and waits, then resumes the same session in the
    same worktree, so no work is lost and no attempt is spent. Time spent waiting does not count against `seconds`.
    Only a limit that outlasts `usage_max_wait_minutes` fails the job (retryable, pausing the worker)."""
    waited = 0.0
    while True:
        try:
            return _claude_once(profile, model, session, cwd, prompt, seconds, resume)
        except _UsageLimit:
            step = profile.usage_pause_minutes * 60
            if waited + step > profile.usage_max_wait_minutes * 60:
                raise JobFailed(
                    "model_error",
                    "usage limit",
                    retryable=True,
                    pause_seconds=profile.usage_pause_minutes * 60,
                ) from None
            _sleep(step)
            waited += step
            prompt, resume = CONTINUE_NOTE, True


def run_checks(profile: Profile, cwd: Path) -> tuple[bool, str]:
    """(all passed, the failed checks' output for the agent). Output stays local: it goes to claude, never to a log."""
    failed = []
    for cmd in profile.handback_checks:
        try:
            ran = run_command(cmd, "", cwd, agent_env(profile), CHECK_SECONDS)
        except OSError as e:
            failed.append(f"$ {' '.join(cmd)}\n({type(e).__name__}: it did not start)")
            continue
        if ran.timed_out:
            failed.append(f"$ {' '.join(cmd)}\n(timed out)")
        elif ran.returncode != 0:
            out = (ran.stdout + ran.stderr)[-CHECK_OUTPUT_CHARS:]
            failed.append(f"$ {' '.join(cmd)} (exit {ran.returncode})\n{out}")
    return not failed, "\n\n".join(failed)


def _handback(job: Job, brief: Brief, profile: Profile, doc: dict, path: Path, session: str, pr: dict | None,
              stamp: dict, worker: str) -> bytes:  # fmt: skip
    answer = doc.get("structured_output") if isinstance(doc.get("structured_output"), dict) else {}
    check = answer.get("check") if isinstance(answer.get("check"), dict) else {}
    calls = answer.get("denied_calls") if isinstance(answer.get("denied_calls"), list) else []
    denials = (
        doc.get("permission_denials") if isinstance(doc.get("permission_denials"), list) else []
    )
    out = {
        "schema": HANDBACK_SCHEMA,
        "job_id": job.job_id,
        "follow_up_of": brief.follow_up_of,
        "profile": profile.name,
        "model": job.model,
        "pr": {"number": pr["number"], "url": pr["url"]} if pr else None,
        "head_commit": worktree.head(path),
        "auto_merge": bool(pr and pr["auto_merge"]),
        "check": {"passed": check.get("passed") is True, "summary": str(check.get("summary", ""))},
        "stamp": stamp,
        "denied_calls": [c for c in calls if isinstance(c, str)],
        "denied_tools": sorted(
            {
                d["tool_name"]
                for d in denials
                if isinstance(d, dict) and isinstance(d.get("tool_name"), str)
            }
        ),
        "report": str(answer.get("report", doc.get("result", ""))),
        "session_id": session,
        "worker": worker,
    }
    return json.dumps(out, ensure_ascii=False, indent=2).encode("utf-8")


def make_agent(
    profiles: dict[str, Profile],
    *,
    pr_lookup: Callable[[Path], dict | None] = gh_pr,
    worker_name: str | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Runner:
    if not profiles:
        raise SystemExit("fleet-worker: FLEET_AGENT_PROFILES names no profile")
    name = worker_name or socket.gethostname()

    def agent(
        job: Job,
        keepalive: Callable[[], None],
        /,
        fetch_input: Callable[[Path], None] | None = None,
    ) -> bytes:
        if not SAFE_NAME.fullmatch(job.job_id):
            raise JobFailed("bad_input", "job id is not a safe file name", retryable=False)
        if job.model not in MODEL_ALIASES:
            raise JobFailed("bad_input", "unknown model", retryable=False)
        if fetch_input is None:
            raise JobFailed("bad_input", "no tailnet input for this job", retryable=False)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "brief.json"
            fetch_input(dest)
            raw = dest.read_bytes()
        try:
            brief = parse_brief(raw)
        except BadBrief as e:
            raise JobFailed("bad_input", f"brief: {e.code}", retryable=False) from None
        profile = profiles.get(brief.profile)
        if profile is None:
            raise JobFailed("bad_input", "brief names a profile this worker lacks", retryable=False)
        deadline = clock() + profile.time_limit_minutes * 60
        registry = worktree.Registry(profile.worktrees / "registry.json")
        path, branch = worktree.add(
            profile.repo, profile.worktrees, job.job_id, brief.base_commit, profile.hooks_path
        )
        session = str(uuid.uuid4())  # ours, so a crash still leaves a session id to resume
        registry.put(job.job_id, path=str(path), branch=branch, session_id=session, profile=profile.name,
                     model=job.model, repo=str(profile.repo))  # fmt: skip
        log.info("agent session started", extra={"job_id": job.job_id})
        prompt = (
            PREAMBLE.format(branch=branch, check=profile.check or "the project's check")
            + brief.text
        )
        doc = _claude(
            profile, job.model, session, path, prompt, _left(deadline, clock), resume=False
        )
        keepalive()
        passed, _ = run_checks(profile, path)
        if not passed:
            raise JobFailed("bad_output", "hand-back check failed", retryable=False)
        stamp = {"needed": False, "stamped": True, "resumes": 0}
        pr = pr_lookup(path)
        if pr is not None:
            registry.put(job.job_id, pr=pr["number"])
        log.info("agent session ended", extra={"job_id": job.job_id})
        return _handback(job, brief, profile, doc, path, session, pr, stamp, name)

    agent.prompt_versions = frozenset({PROMPT_VERSION})
    agent.models = frozenset(MODEL_ALIASES)
    agent.wants_input = True
    agent.holds = frozenset(p.hold for p in profiles.values())
    return agent
```

- [ ] **Step 7: Wire the runner into the CLI**

`cli.py`:

```python
def _agent(config: "Config") -> Runner:
    from .agent.profile import BadProfiles, load_profiles
    from .agent.runner import make_agent

    path = config.agent_env.get("FLEET_AGENT_PROFILES", "").strip()
    if not path:
        raise SystemExit(
            "fleet-worker: the agent runner needs FLEET_AGENT_PROFILES (a profile file, ADR 0117)"
        )
    try:
        profiles = load_profiles(Path(path))
    except BadProfiles as e:
        raise SystemExit(f"fleet-worker: FLEET_AGENT_PROFILES: {e}") from None
    return make_agent(profiles)
```

`RUNNERS` gains `"agent": _agent,`. After `TEST_RUNNERS`, add
`EXPLICIT_ONLY = {"agent"}  # never offered by auto: it runs code with the maintainer's Claude login (ADR 0117)`, and
`runner_names` returns `[n for n in RUNNERS if n not in TEST_RUNNERS | EXPLICIT_ONLY]` for `auto`.

`Config.__init__` adds `self.agent_env = {k: v for k, v in env.items() if k.startswith("FLEET_AGENT_")}`.

`build()`:

```python
    tailnet_store = None
    if "agent" in config.runner_names:
        from .agent.tailnet import TailnetStore, scp_tailnet_from_env

        tailnet = scp_tailnet_from_env(config.agent_env)
        tailnet_store = lambda lease: TailnetStore(lease, tailnet)  # noqa: E731
    broker = HttpBroker(
        client, runner.prompt_versions, runner.models, allow_http=config.allow_http,
        holds=getattr(runner, "holds", frozenset()),
    )  # fmt: skip
```

and passes `tailnet_store=tailnet_store` to `Worker(...)`. Add `from pathlib import Path` to `cli.py` if it is not
imported.

- [ ] **Step 8: Run the tests to verify they pass**

Run: `cd worker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_agent_brief.py tests/test_agent_profile.py tests/test_agent_runner.py tests/test_cli_agent.py tests/test_cli_auto.py tests/test_cli.py tests/test_agent_transport.py`
Expected: all pass. This is the first end-to-end: a brief in a folder outbox, the worker loop, the fake claude, a
hand-back in the folder inbox with its hash declared.

- [ ] **Step 9: Commit**

```bash
git add worker/src/fleet_worker/agent worker/src/fleet_worker/cli.py worker/tests/fake_claude.py worker/tests/agent_fixtures.py worker/tests/test_agent_brief.py worker/tests/test_agent_profile.py worker/tests/test_agent_runner.py worker/tests/test_cli_agent.py
git commit -m "feat(worker): agent runner runs a brief in its own worktree with headless Claude Code (ADR 0117)"
```

---

### Task 6: Stamp retries, follow-ups and worktree cleanup

**Files:**
- Modify: `worker/src/fleet_worker/agent/brief.py` (follow-up form), `worker/src/fleet_worker/agent/runner.py`
  (resume loop, follow-ups), `worker/src/fleet_worker/agent/worktree.py` (`cleanup`), `worker/src/fleet_worker/cli.py`
  (`_agent` runs the cleanup), `broker/src/fleet_broker/agent.py` (`follow-up`)
- Test: `worker/tests/test_agent_followup.py`, `worker/tests/test_agent_brief.py`, `broker/tests/test_fleet_agent.py`

**Interfaces:**
- Consumes: Task 5's `make_agent`, `Registry`, `run_checks`, `_claude`; Task 1's `done_by` in job states; Task 4's
  `read_handback`, `_state`, `_post`, `write_brief`, `job_id_for`.
- Produces: `MAX_RESUMES = 2`; `worktree.cleanup(registry: Registry, pr_state: Callable[[Path, int], str | None]) -> list[str]`;
  brief follow-up form (`Brief.follow_up_of`, `Brief.message`); `fleet-agent follow-up JOB_ID MESSAGE`.

- [ ] **Step 1: Write the failing tests**

Add to `worker/tests/test_agent_brief.py`:

```python
def test_a_follow_up_brief_parses():
    raw = json.dumps({"schema": "agent-brief-v1", "profile": "demo", "follow_up_of": "agent-1",
                      "message": "fix the conflict", "nonce": "0" * 16}).encode()  # fmt: skip
    b = parse_brief(raw)
    assert (b.follow_up_of, b.message, b.base_commit, b.text) == (
        "agent-1",
        "fix the conflict",
        None,
        None,
    )


@pytest.mark.parametrize(
    "fu, msg, code", [("../x", "m", "follow_up_of"), ("agent-1", " ", "message")]
)
def test_a_bad_follow_up_names_what_is_wrong(fu, msg, code):
    raw = json.dumps(
        {"schema": "agent-brief-v1", "profile": "demo", "follow_up_of": fu, "message": msg}
    ).encode()
    with pytest.raises(BadBrief) as e:
        parse_brief(raw)
    assert e.value.code == code
```

`worker/tests/test_agent_followup.py`:

```python
"""ADR 0117: the worker runs the hand-back checks and resumes the session with their output up to twice; a follow-up
resumes the same session in the kept worktree; a worktree goes once its PR is merged or closed."""

import json

import pytest
from agent_fixtures import git
from fleet_worker.agent import worktree
from fleet_worker.loop import JobFailed
from agent_fixtures import brief_bytes
from test_agent_runner import calls, env, make_runner, run  # noqa: F401 (env is a fixture)


def follow_up(job_id: str, message: str) -> bytes:
    return json.dumps({"schema": "agent-brief-v1", "profile": "demo", "follow_up_of": job_id,
                       "message": message, "nonce": "1" * 16}).encode()  # fmt: skip


def test_a_missing_stamp_resumes_the_session_with_the_check_output(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, mode="stamp-on-resume")

    hb = run(runner, brief_bytes(base))
    assert hb["stamp"] == {"needed": True, "stamped": True, "resumes": 1}
    first, second = calls(env)
    assert second["args"][second["args"].index("--resume") + 1] == hb["session_id"]
    assert "(exit 1)" in second["stdin"]  # the check's output went back to the agent


def test_a_stamp_still_missing_after_two_resumes_fails_the_job(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, mode="no-stamp")

    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base))
    assert (e.value.reason, e.value.detail, e.value.retryable) == (
        "bad_output", "hand-back check failed after 2 resumes", False,
    )  # fmt: skip
    assert len(calls(env)) == 3


def test_a_follow_up_resumes_the_same_session_in_the_kept_worktree(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch)

    first = run(runner, brief_bytes(base), job_id="agent-a")
    again = run(runner, follow_up("agent-a", "MERGE CONFLICT NOTE"), job_id="agent-b")
    last = calls(env)[-1]
    assert last["args"][last["args"].index("--resume") + 1] == first["session_id"]
    assert last["cwd"] == str(env / "wt" / "agent-a") and "MERGE CONFLICT NOTE" in last["stdin"]
    assert (again["session_id"], again["follow_up_of"]) == (first["session_id"], "agent-a")
    reg = worktree.Registry(env / "wt" / "registry.json")
    assert reg.get("agent-b")["path"] == reg.get("agent-a")["path"]


def test_a_follow_up_without_a_kept_worktree_is_bad_input(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch)
    with pytest.raises(JobFailed) as e:
        run(runner, follow_up("agent-gone", "hello"), job_id="agent-b")
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert not (env / "calls.jsonl").exists()  # no session was started


def test_cleanup_removes_worktrees_whose_pr_is_merged_or_closed_and_keeps_branches(
    env, monkeypatch
):
    runner, repo, base = make_runner(env, monkeypatch)

    for job_id in ("agent-m", "agent-c", "agent-o"):
        run(runner, brief_bytes(base), job_id=job_id)
    reg = worktree.Registry(env / "wt" / "registry.json")
    for job_id, pr in (("agent-m", 1), ("agent-c", 2), ("agent-o", 3)):
        reg.put(job_id, pr=pr)
    reg.put("agent-n", path=str(env / "wt" / "agent-n"), repo=str(repo))  # no PR: kept for a human
    states = {1: "MERGED", 2: "CLOSED", 3: "OPEN"}
    removed = worktree.cleanup(reg, lambda path, number: states[number])
    assert sorted(removed) == ["agent-c", "agent-m"]
    assert not (env / "wt" / "agent-m").exists() and (env / "wt" / "agent-o").is_dir()
    assert (
        "agent/agent-m"
        in git("for-each-ref", "--format=%(refname:short)", "refs/heads/agent/", cwd=repo).split()
    )
    assert {j for j, _ in reg.items()} == {"agent-o", "agent-n"}
```

Add to `broker/tests/test_fleet_agent.py`:

```python
def test_follow_up_pins_a_new_job_to_the_worker_that_did_the_first(
    tmp_path, env, posted, monkeypatch, capsys
):
    sha = handback(
        tmp_path, "agent-1", {"job_id": "agent-1", "profile": "metaphor", "model": "claude-opus"}
    )
    states(
        monkeypatch,
        {
            "job_id": "agent-1",
            "state": "done",
            "attempts": 1,
            "result_sha256": sha,
            "done_by": "laptop",
        },
    )
    assert agent.main(["follow-up", "agent-1", "the merge queue reports a conflict"], env) == 0
    job = posted[0]
    doc = json.loads((tmp_path / "out" / f"{job['input_sha256']}.json").read_bytes())
    assert (doc["follow_up_of"], doc["message"], doc["profile"]) == (
        "agent-1", "the merge queue reports a conflict", "metaphor",
    )  # fmt: skip
    assert job == {
        "job_id": f"agent-{job['input_sha256'][:20]}", "input_sha256": job["input_sha256"], "model": "claude-opus",
        "prompt_version": "agent-v1", "data_class": "derived", "transport": "tailnet",
        "requires": ["profile:metaphor"], "pinned_to": "laptop",
    }  # fmt: skip
    assert capsys.readouterr().out.strip() == job["job_id"]


def test_follow_up_of_a_job_that_is_not_done_is_refused(env, posted, monkeypatch):
    states(monkeypatch, {"job_id": "agent-1", "state": "leased", "attempts": 1})
    assert agent.main(["follow-up", "agent-1", "hello"], env) == 1
    assert posted == []
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd worker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_agent_followup.py tests/test_agent_brief.py`
and `cd broker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_fleet_agent.py`
Expected: FAIL (stamp resumes 0, `BadBrief: base_commit` for a follow-up, `AttributeError: ... cleanup`, argparse
`invalid choice: 'follow-up'`).

- [ ] **Step 3: Implement the follow-up brief**

In `brief.py`, add `_JOB = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,199}")` and, in `parse_brief` after the profile
check:

```python
    if "follow_up_of" in doc:
        fu, msg = doc.get("follow_up_of"), doc.get("message")
        if not (isinstance(fu, str) and _JOB.fullmatch(fu)):
            raise BadBrief("follow_up_of")
        if not (isinstance(msg, str) and msg.strip()):
            raise BadBrief("message")
        return Brief(profile, follow_up_of=fu, message=msg)
```

- [ ] **Step 4: Implement resumes and follow-ups in the runner**

In `runner.py`, add:

```python
MAX_RESUMES = 2
RESUME_NOTE = (
    "The worker ran the project's hand-back checks after you ended, and they failed. Fix what they report (for a "
    "missing stamp, stamp the change the project's way), commit, and answer the schema again.\n\n"
)
FOLLOW_UP_NOTE = "A follow-up from the project's main session about your PR:\n\n"


def _settle_checks(
    profile, model, session, path, deadline, clock, keepalive, doc
) -> tuple[dict, dict]:
    """Run the hand-back checks; on a failure resume the session with their output, at most MAX_RESUMES times.
    (the last claude answer, the stamp facts)."""
    passed, output = run_checks(profile, path)
    needed, resumes = not passed, 0
    while not passed:
        if resumes == MAX_RESUMES:
            raise JobFailed(
                "bad_output", f"hand-back check failed after {MAX_RESUMES} resumes", retryable=False
            )
        resumes += 1
        doc = _claude(
            profile, model, session, path, RESUME_NOTE + output, _left(deadline, clock), resume=True
        )
        keepalive()
        passed, output = run_checks(profile, path)
    return doc, {"needed": needed, "stamped": True, "resumes": resumes}
```

In `agent()`, replace everything from `deadline = ...` through the `stamp = ...` line with:

```python
deadline = clock() + profile.time_limit_minutes * 60
registry = worktree.Registry(profile.worktrees / "registry.json")
if brief.follow_up_of is not None:
    entry = registry.get(brief.follow_up_of)
    if entry is None or not Path(entry.get("path", "")).is_dir():
        raise JobFailed("bad_input", "no kept worktree for the job followed up", retryable=False)
    path, session = Path(entry["path"]), entry["session_id"]
    registry.put(job.job_id, **{**entry, "model": job.model})  # the same worktree and session
    log.info("agent session resumed for a follow-up", extra={"job_id": job.job_id})
    prompt, resume = FOLLOW_UP_NOTE + brief.message, True
else:
    path, branch = worktree.add(
        profile.repo, profile.worktrees, job.job_id, brief.base_commit, profile.hooks_path
    )
    session = str(uuid.uuid4())  # ours, so a crash still leaves a session id to resume
    registry.put(job.job_id, path=str(path), branch=branch, session_id=session, profile=profile.name,
                 model=job.model, repo=str(profile.repo))  # fmt: skip
    log.info("agent session started", extra={"job_id": job.job_id})
    prompt = (
        PREAMBLE.format(branch=branch, check=profile.check or "the project's check") + brief.text
    )
    resume = False
doc = _claude(profile, job.model, session, path, prompt, _left(deadline, clock), resume=resume)
keepalive()
doc, stamp = _settle_checks(profile, job.model, session, path, deadline, clock, keepalive, doc)
```

(The lines after it, `pr = pr_lookup(path)` to the `return`, stay.)

- [ ] **Step 5: Implement cleanup and run it at worker start**

In `worktree.py`:

```python
def cleanup(registry: Registry, pr_state) -> list[str]:
    """Remove the worktree of every job whose PR is merged or closed (spec decision 11); branches stay. A job and its
    follow-ups share a worktree and go together. A job without a PR keeps its worktree for a human. The ids dropped."""
    entries = registry.items()
    gone: set[str] = set()
    for _, e in entries:
        pr, path = e.get("pr"), e.get("path")
        if not isinstance(pr, int) or not isinstance(path, str) or path in gone:
            continue
        if pr_state(Path(path), pr) in ("MERGED", "CLOSED") and remove(Path(e["repo"]), Path(path)):
            gone.add(path)
    removed = [job_id for job_id, e in entries if e.get("path") in gone]
    registry.drop(removed)
    return removed
```

In `cli._agent`, before `return make_agent(profiles)`:

```python
    from .agent import worktree
    from .agent.github import gh_pr_state

    for p in profiles.values():
        removed = worktree.cleanup(worktree.Registry(p.worktrees / "registry.json"), gh_pr_state)
        if removed:
            log.info("removed %d agent worktrees whose PR is merged or closed", len(removed))
```

- [ ] **Step 6: Implement `fleet-agent follow-up`**

In `broker/src/fleet_broker/agent.py`, extend the module docstring usage with
`fleet-agent follow-up JOB_ID MESSAGE`, and add:

```python
def follow_up(a: argparse.Namespace, env: dict[str, str]) -> int:
    if not a.message.strip():
        raise ValueError("the message is empty")
    st = _state(env, a.job_id)
    if st["state"] != "done" or not st.get("done_by"):
        raise Refused(f"job {a.job_id} is {st['state']}: only a done job can be followed up")
    original = read_handback(env, a.job_id, str(st.get("result_sha256") or ""))
    profile, model = original.get("profile"), original.get("model")
    if not (isinstance(profile, str) and _PROFILE.fullmatch(profile)) or model not in MODELS:
        raise Refused(f"the hand-back of job {a.job_id} names no profile or model")
    requires = [f"profile:{profile}"]
    doc = {"schema": BRIEF_SCHEMA, "profile": profile, "follow_up_of": a.job_id, "message": a.message,
           "nonce": secrets.token_hex(8)}  # fmt: skip
    sha = write_brief(folder(env, "FLEET_AGENT_OUTBOX", "outbox"), doc)
    job = {"job_id": job_id_for(sha), "input_sha256": sha, "model": model, "prompt_version": PROMPT_VERSION,
           "data_class": "derived", "transport": "tailnet", "requires": requires, "pinned_to": st["done_by"]}  # fmt: skip
    _post(env, job)
    print(job["job_id"], flush=True)
    return 0
```

In `_parser()`:

```python
f = sub.add_parser(
    "follow-up", help="send a note to the same session on the same worker; prints the new job id"
)
f.add_argument("job_id")
f.add_argument("message")
```

In `main()`, dispatch `follow_up(a, env)` for `a.command == "follow-up"`.

- [ ] **Step 7: Run the tests to verify they pass**

Run: `cd worker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_agent_followup.py tests/test_agent_brief.py tests/test_agent_runner.py tests/test_cli_agent.py`
and `cd broker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_fleet_agent.py`
Expected: all pass. `test_a_failed_hand_back_check_fails_the_job` (Task 5) now fails after two resumes with the new
detail; update its assertion to `("bad_output", False)` only if it compared the detail (it does not).

- [ ] **Step 8: Commit**

```bash
git add worker/src/fleet_worker/agent worker/src/fleet_worker/cli.py worker/tests/test_agent_followup.py worker/tests/test_agent_brief.py broker/src/fleet_broker/agent.py broker/tests/test_fleet_agent.py
git commit -m "feat(agent): stamp resumes, pinned follow-ups and worktree cleanup (ADR 0117)"
```

---

### Task 7: Local builds

**Files:**
- Create: `worker/src/fleet_worker/agent/builds.py`
- Modify: `worker/src/fleet_worker/agent/profile.py` (`Build`, `builds` key), `worker/src/fleet_worker/agent/proc.py`
  (`run_to_file`), `worker/src/fleet_worker/agent/runner.py` (holds, refresh before claude)
- Test: `worker/tests/test_agent_builds.py`

**Interfaces:**
- Consumes: `worktree.add` (Task 5), `Brief.requires`, `agent_env`.
- Produces: `profile.Build(name, dir, files=(), repo_paths=(), command=(), rebuild_command=(), rebuild_paths=())`;
  `Profile.builds: tuple[Build, ...] = ()`; `builds.key_parts(build, repo, base) -> list[list[str]]`;
  `builds.build_key(parts) -> str`; `builds.static_holds(build) -> set[str]`;
  `builds.refresh(build, worktree_path, base, env) -> None` (raises `JobFailed`); `proc.run_to_file(cmd, cwd, env, seconds, log_path) -> int | None`.
  Hold names: every build gives `<name>`; a build with no `repo_paths` also gives `<name>:<first 16 hex of key>`; the
  key of a build with exactly one file and no repo paths is that file's SHA-256 (so the desktop computes the game's
  hold with `Get-FileHash`).

- [ ] **Step 1: Write the failing tests**

`worker/tests/test_agent_builds.py`:

```python
"""Local builds (ADR 0117, GLOSSARY "Local build"): keyed by their inputs, rebuilt when the key changes, never moved."""

import hashlib
import os
import sys

import pytest
from agent_fixtures import brief_bytes, git, make_repo, write_profiles
from fleet_worker.agent import builds
from fleet_worker.agent.profile import Build, load_profiles
from fleet_worker.agent.runner import make_agent
from fleet_worker.loop import JobFailed
from test_agent_runner import PR, env, run  # noqa: F401 (env is a fixture)

ENV = dict(os.environ)  # a child Python on Windows needs SYSTEMROOT and the rest
COUNT = [
    sys.executable,
    "-c",
    "import pathlib; p = pathlib.Path('{out}'); p.write_text(p.read_text() + 'x' if p.exists() else 'x')",
]


def counter(tmp_path, name="count.txt"):
    out = tmp_path / name
    return [a.replace("{out}", out.as_posix()) for a in COUNT], out


def test_a_single_file_build_is_keyed_by_the_files_sha256(tmp_path):
    exe = tmp_path / "METAPHOR.exe"
    exe.write_bytes(b"MZ fake exe")
    b = Build("game", tmp_path / "b", files=(exe,))
    key = hashlib.sha256(b"MZ fake exe").hexdigest()
    assert builds.build_key(builds.key_parts(b, tmp_path, "")) == key
    assert builds.static_holds(b) == {"game", f"game:{key[:16]}"}


def test_a_repo_build_key_follows_its_paths_at_the_base_commit(tmp_path, monkeypatch):
    repo, first = make_repo(tmp_path)
    (repo / "sig.json").write_text("{}", encoding="utf-8")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "sig", cwd=repo)
    second = git("rev-parse", "HEAD", cwd=repo)
    (repo / "other.txt").write_text("x", encoding="utf-8")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "other", cwd=repo)
    third = git("rev-parse", "HEAD", cwd=repo)
    b = Build("ghidra", tmp_path / "b", repo_paths=("sig.json",))
    keys = [builds.build_key(builds.key_parts(b, repo, c)) for c in (first, second, third)]
    assert keys[0] != keys[1] and keys[1] == keys[2]
    assert builds.static_holds(b) == {"ghidra"}


def test_refresh_builds_once_per_key(tmp_path):
    repo, base = make_repo(tmp_path)
    cmd, out = counter(tmp_path)
    b = Build("ghidra", tmp_path / "b", repo_paths=("README.md",), command=tuple(cmd))
    builds.refresh(b, repo, base, ENV)
    builds.refresh(b, repo, base, ENV)
    assert out.read_text() == "x"


def test_refresh_uses_the_rebuild_command_when_a_rebuild_path_changed(tmp_path):
    repo, first = make_repo(tmp_path)
    build_cmd, built = counter(tmp_path, "built.txt")
    rebuild_cmd, rebuilt = counter(tmp_path, "rebuilt.txt")
    b = Build("ghidra", tmp_path / "b", repo_paths=("README.md",), command=tuple(build_cmd),
              rebuild_command=tuple(rebuild_cmd), rebuild_paths=("README.md",))  # fmt: skip
    builds.refresh(b, repo, first, ENV)
    (repo / "README.md").write_text("changed\n", encoding="utf-8")
    git("commit", "-q", "-am", "change", cwd=repo)
    builds.refresh(b, repo, git("rev-parse", "HEAD", cwd=repo), ENV)
    assert (built.read_text(), rebuilt.read_text()) == ("x", "x")


def test_a_failed_build_fails_the_job_naming_the_build_and_keeps_its_log(tmp_path):
    repo, base = make_repo(tmp_path)
    fail = (sys.executable, "-c", "print('ghidra says no'); raise SystemExit(4)")
    b = Build("ghidra", tmp_path / "b", repo_paths=("README.md",), command=fail)
    with pytest.raises(JobFailed) as e:
        builds.refresh(b, repo, base, ENV)
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "ghidra" in e.value.detail and "exit 4" in e.value.detail
    assert "ghidra says no" in (tmp_path / "b" / "ghidra.log").read_text(encoding="utf-8")
    assert not (tmp_path / "b" / "ghidra.key.json").exists()  # a failed build never records its key


def make(env, monkeypatch, builds_doc):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    repo, base = make_repo(env)
    profiles = load_profiles(write_profiles(env / "profiles.json", repo, env, builds=builds_doc))
    return make_agent(profiles, pr_lookup=lambda wt: PR, worker_name="laptop"), base


def test_the_runner_holds_its_builds(env, monkeypatch):
    exe = env / "METAPHOR.exe"
    exe.write_bytes(b"MZ")
    runner, _ = make(env, monkeypatch, [
        {"name": "game", "dir": str(env / "b"), "files": [str(exe)]},
        {"name": "ghidra", "dir": str(env / "b"), "repo_paths": ["README.md"]},
    ])  # fmt: skip
    key = hashlib.sha256(b"MZ").hexdigest()
    assert runner.holds == frozenset({"profile:demo", "game", f"game:{key[:16]}", "ghidra"})


def test_a_required_build_is_refreshed_before_the_agent_starts(env, monkeypatch):
    cmd, out = counter(env)
    runner, base = make(env, monkeypatch, [{"name": "ghidra", "dir": str(env / "b"), "repo_paths": ["README.md"],
                                             "command": cmd}])  # fmt: skip
    run(runner, brief_bytes(base, requires=("profile:demo", "ghidra")))
    assert out.read_text() == "x"


def test_a_build_the_brief_does_not_require_is_left_alone(env, monkeypatch):
    cmd, out = counter(env)
    runner, base = make(env, monkeypatch, [{"name": "ghidra", "dir": str(env / "b"), "repo_paths": ["README.md"],
                                             "command": cmd}])  # fmt: skip
    run(runner, brief_bytes(base))
    assert not out.exists()


def test_a_failed_required_build_stops_the_job_before_claude(env, monkeypatch):
    runner, base = make(env, monkeypatch, [{"name": "ghidra", "dir": str(env / "b"), "repo_paths": ["README.md"],
                                             "command": [sys.executable, "-c", "raise SystemExit(1)"]}])  # fmt: skip
    with pytest.raises(JobFailed):
        run(runner, brief_bytes(base, requires=("profile:demo", "ghidra")))
    assert not (env / "calls.jsonl").exists()
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd worker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_agent_builds.py`
Expected: FAIL (`ImportError: cannot import name 'builds'`).

- [ ] **Step 3: Implement**

`profile.py`: add the `Build` dataclass and parse `builds`:

```python
@dataclass(frozen=True)
class Build:
    """A Local build (GLOSSARY): made on this machine from private files and the repo, keyed by its inputs."""

    name: str
    dir: Path  # where its key (<name>.key.json) and log (<name>.log) live
    files: tuple[Path, ...] = ()  # private inputs (the game exe): hashed, never copied
    repo_paths: tuple[str, ...] = ()  # repo inputs, read at the job's base commit (git blob ids)
    command: tuple[
        str, ...
    ] = ()  # run in the job's worktree when the key changed; empty: nothing to build
    rebuild_command: tuple[str, ...] = ()  # instead of `command` when a rebuild path changed
    rebuild_paths: tuple[str, ...] = ()
```

Add `"builds"` to `_KEYS`, `builds: tuple[Build, ...] = ()` as the last `Profile` field, and in `load_profiles`:

```python
build_list = p.get("builds", [])
if not isinstance(build_list, list):
    raise BadProfiles(f"profile {name}: builds is a list")
parsed = []
for b in build_list:
    what = f"profile {name}: build {b.get('name') if isinstance(b, dict) else b!r}"
    if not isinstance(b, dict) or not (
        isinstance(b.get("name"), str) and _NAME.fullmatch(b["name"])
    ):
        raise BadProfiles(f"{what}: a name of lowercase letters, digits and -")
    if unknown := sorted(
        set(b)
        - {"name", "dir", "files", "repo_paths", "command", "rebuild_command", "rebuild_paths"}
    ):
        raise BadProfiles(f"{what}: unknown keys {unknown}")
    if not isinstance(b.get("dir"), str) or not (b.get("files") or b.get("repo_paths")):
        raise BadProfiles(f"{what}: needs dir and at least one of files, repo_paths")
    opt = lambda key: _strs(b[key], f"{what}: {key}") if b.get(key) else ()  # noqa: E731
    parsed.append(Build(b["name"], Path(b["dir"]), tuple(Path(f) for f in opt("files")), opt("repo_paths"),
                        opt("command"), opt("rebuild_command"), opt("rebuild_paths")))  # fmt: skip
if len({b.name for b in parsed}) != len(parsed):
    raise BadProfiles(f"profile {name}: two builds share a name")
```

and pass `builds=tuple(parsed)` to `Profile(...)`.

`proc.py`, add:

```python
def run_to_file(
    cmd: Sequence[str], cwd: Path, env: dict[str, str], seconds: float, log_path: Path
) -> int | None:
    """Run with stdout and stderr into `log_path`; the exit code, or None when killed at the time limit."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(list(cmd), cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log_file,
                                stderr=subprocess.STDOUT, **_group())  # fmt: skip
        _contain(proc)

        def stop() -> None:
            if proc.poll() is None:
                _kill_tree(proc)

        with _LIVE_LOCK:
            _LIVE[proc] = stop
        deadline = time.monotonic() + seconds
        try:
            while True:
                try:
                    return proc.wait(max(0.0, min(WAIT_SLICE_SECONDS, deadline - time.monotonic())))
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        _kill_tree(proc)
                        proc.wait()
                        return None
        finally:
            if proc.poll() is None:
                _kill_tree(proc)
                proc.wait()
            with _LIVE_LOCK:
                _LIVE.pop(proc, None)
```

`worker/src/fleet_worker/agent/builds.py`:

```python
"""Local builds (ADR 0117): a build is refreshed before a job that requires it when its key changed. The key covers
its private files' SHA-256 and the git blob ids of its repo paths at the job's base commit. Nothing built here leaves
the machine; the log stays in the build's folder. A failure names the build, never a path (the /fail detail rule)."""

import hashlib
import json
import subprocess
from pathlib import Path

from ..loop import JobFailed
from .proc import run_to_file
from .profile import Build

BUILD_SECONDS = 3 * 3600.0


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _blob(repo: Path, base: str, path: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), "rev-parse", f"{base}:{path}"], capture_output=True, text=True,
                       check=False, timeout=60)  # fmt: skip
    return r.stdout.strip() if r.returncode == 0 else "missing"


def key_parts(build: Build, repo: Path, base: str) -> list[list[str]]:
    try:
        parts = [["file", f.name, _sha256_file(f)] for f in build.files]
    except OSError:
        raise JobFailed(
            "bad_input", f"local build {build.name}: an input file is missing", retryable=False
        ) from None
    return parts + [["repo", p, _blob(repo, base, p)] for p in build.repo_paths]


def build_key(parts: list[list[str]]) -> str:
    if len(parts) == 1 and parts[0][0] == "file":
        return parts[0][2]  # one file alone: its own SHA-256, which the submitter can compute too
    return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()


def static_holds(build: Build) -> set[str]:
    """What the worker reports for this build at start. A build with repo paths is refreshed per job, so its name
    alone; one of private files only also reports its key, so a job can ask for that exact build."""
    if build.repo_paths:
        return {build.name}
    return {build.name, f"{build.name}:{build_key(key_parts(build, Path('.'), ''))[:16]}"}


def _state_path(build: Build) -> Path:
    return build.dir / f"{build.name}.key.json"


def refresh(build: Build, worktree_path: Path, base: str, env: dict[str, str]) -> None:
    parts = key_parts(build, worktree_path, base)
    key = build_key(parts)
    try:
        old = json.loads(_state_path(build).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = None
    if isinstance(old, dict) and old.get("key") == key:
        return
    if build.command:
        old_repo = (
            {p: h for kind, p, h in (old or {}).get("parts", []) if kind == "repo"}
            if isinstance(old, dict)
            else {}
        )
        new_repo = {p: h for kind, p, h in parts if kind == "repo"}
        rebuild = bool(old_repo) and any(
            old_repo.get(p) != new_repo.get(p) for p in build.rebuild_paths
        )
        cmd = build.rebuild_command if rebuild and build.rebuild_command else build.command
        try:
            rc = run_to_file(
                cmd, worktree_path, env, BUILD_SECONDS, build.dir / f"{build.name}.log"
            )
        except OSError:
            raise JobFailed(
                "bad_input", f"local build {build.name} did not start", retryable=False
            ) from None
        if rc != 0:
            why = "timed out" if rc is None else f"exit {rc}"
            raise JobFailed("bad_input", f"local build {build.name} failed ({why}); its log is in the build folder",
                            retryable=False)  # fmt: skip
    build.dir.mkdir(parents=True, exist_ok=True)
    _state_path(build).write_text(json.dumps({"key": key, "parts": parts}), encoding="utf-8")
```

`runner.py`: import `from . import builds`; in `make_agent` set

```python
agent.holds = frozenset(
    {p.hold for p in profiles.values()}
    | {h for p in profiles.values() for b in p.builds for h in builds.static_holds(b)}
)
```

and in `agent()`, in the new-brief branch right after `registry.put(...)` and before `log.info("agent session started", ...)`:

```python
            wanted = {r.split(":", 1)[0] for r in brief.requires}
            for b in profile.builds:
                if b.name in wanted:
                    builds.refresh(b, path, brief.base_commit, agent_env(profile))
                    keepalive()
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd worker && uv run -q --locked --python 3.11 pytest -q -p no:cacheprovider tests/test_agent_builds.py tests/test_agent_profile.py tests/test_agent_runner.py tests/test_agent_followup.py`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add worker/src/fleet_worker/agent worker/tests/test_agent_builds.py
git commit -m "feat(worker): local builds keyed by their inputs, refreshed before the jobs that need them (ADR 0117)"
```

---

### Task 8: Worker install script, guard hooks and the runbook

**Files:**
- Create: `scripts/agent-worker/setup.ps1`, `scripts/agent-worker/hooks/no_game_launch.py`,
  `scripts/agent-worker/hooks/no_game_launch.cases.json`, `scripts/agent-worker/hooks/no_git_stash.py`,
  `scripts/agent-worker/hooks/no_git_stash.cases.json`
- Modify: `docs/runbook.md` (new section after `## Rendering on the fleet (ADR 0094)`, before
  `## A chapter through pass 2 v2 (ADR 0067)`)
- Test: `scripts/tests/test_agent_worker.py`

**Interfaces:**
- Consumes: the profile file format (Tasks 5 and 7), `fleet-agent` (Tasks 4 and 6), the worker env names
  `FLEET_AGENT_PROFILES`, `FLEET_AGENT_SUBMITTER`, `FLEET_AGENT_REMOTE_OUTBOX`, `FLEET_AGENT_REMOTE_INBOX`.
- Produces: `setup.ps1 -ConfigDir <dir> [-DenyDir <abs dir> ...] [-Python <exe>]`: copies the two hooks into
  `<ConfigDir>/fleet-hooks/`, registers them as one `PreToolUse` entry (matcher `Bash|PowerShell`) in
  `<ConfigDir>/settings.json`, adds `Edit(//d/...)/**` and `Write(...)` denies, keeps every other setting, idempotent.
  Each hook reads the PreToolUse JSON on stdin and prints a deny decision or nothing.

- [ ] **Step 1: Write the cases and the failing tests**

`scripts/agent-worker/hooks/no_game_launch.cases.json`:

```json
[
  ["deny", "METAPHOR.exe"],
  ["deny", "./METAPHOR.exe --windowed"],
  ["deny", "& \"D:\\Games\\Metaphor ReFantazio\\METAPHOR.exe\""],
  ["deny", "cd D:/Games/Metaphor; .\\METAPHOR.exe"],
  ["deny", "Start-Process \"D:\\Games\\Metaphor\\METAPHOR.exe\""],
  ["deny", "Start-Process -FilePath METAPHOR.exe -ArgumentList x"],
  ["deny", "cmd /c start \"\" \"C:\\Program Files (x86)\\Steam\\steamapps\\common\\Metaphor\\METAPHOR.exe\""],
  ["deny", "Invoke-Item .\\METAPHOR.exe"],
  ["deny", "explorer.exe steam://rungameid/2679460"],
  ["deny", "ls\nmetaphor.exe"],
  ["allow", "Get-FileHash \"D:\\Games\\Metaphor\\METAPHOR.exe\""],
  ["allow", "sha256sum METAPHOR.exe"],
  ["allow", "ls D:/Games/Metaphor/METAPHOR.exe"],
  ["allow", "Test-Path METAPHOR.exe"],
  ["allow", "python tools/read_exe.py --exe \"D:\\Games\\Metaphor\\METAPHOR.exe\""],
  ["allow", "echo \"never start METAPHOR.exe\""],
  ["allow", "git status"]
]
```

`scripts/agent-worker/hooks/no_git_stash.cases.json` (the user-level guard's cases, kept in step with it):

```json
[
  ["deny", "git stash"],
  ["deny", "git stash push -q -m x -- a.py"],
  ["deny", "cd x && git stash -u"],
  ["deny", "git -C foo stash pop"],
  ["deny", "git stash save hi; ls"],
  ["deny", "git stash clear"],
  ["deny", "ls\ngit stash"],
  ["allow", "git stash list"],
  ["allow", "git stash apply abc"],
  ["allow", "git stash drop stash@{0}"],
  ["allow", "git stash show -p"],
  ["allow", "echo blocking git stash push now"],
  ["allow", "printf 'note: git stash save is blocked'"],
  ["allow", "git status"]
]
```

`scripts/tests/test_agent_worker.py`:

```python
"""scripts/agent-worker (ADR 0117): the PreToolUse guards a headless agent gets on a worker, checked case by case
from their data files, and the setup script that registers them in a project's Claude config folder."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOKS = ROOT / "scripts" / "agent-worker" / "hooks"
SETUP = ROOT / "scripts" / "agent-worker" / "setup.ps1"
PWSH = shutil.which("pwsh")


def decide(hook: str, tool: str, command: str) -> str:
    stdin = json.dumps({"tool_name": tool, "tool_input": {"command": command}})
    r = subprocess.run(
        [sys.executable, str(HOOKS / hook)], input=stdin, capture_output=True, text=True, check=True
    )
    if not r.stdout.strip():
        return "allow"
    return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]


def cases(name: str):
    return [pytest.param(want, cmd, id=f"{want}:{cmd[:40]}") for want, cmd in
            json.loads((HOOKS / name).read_text(encoding="utf-8"))]  # fmt: skip


@pytest.mark.parametrize("want, command", cases("no_game_launch.cases.json"))
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_the_game_launch_guard(want, command, tool):
    assert decide("no_game_launch.py", tool, command) == want


@pytest.mark.parametrize("want, command", cases("no_git_stash.cases.json"))
def test_the_stash_guard(want, command):
    assert decide("no_git_stash.py", "Bash", command) == want


def test_a_hook_given_no_json_allows():
    r = subprocess.run([sys.executable, str(HOOKS / "no_game_launch.py")], input="not json", capture_output=True,
                       text=True, check=True)  # fmt: skip
    assert r.stdout == ""


def setup(config_dir: Path, *args: str) -> dict:
    subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(SETUP), "-ConfigDir", str(config_dir), *args],
                   check=True, capture_output=True, text=True)  # fmt: skip
    return json.loads((config_dir / "settings.json").read_text(encoding="utf-8"))


@pytest.mark.skipif(PWSH is None, reason="PowerShell 7 is not installed")
def test_setup_registers_the_guards_and_denies_and_keeps_the_rest(tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "settings.json").write_text(json.dumps({
        "model": "sonnet", "permissions": {"deny": ["Read(./.env)"]},
        "hooks": {"PreToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "keep-me"}]}]},
    }), encoding="utf-8")  # fmt: skip
    args = ("-DenyDir", "D:\\Games\\Metaphor", "-DenyDir", "/srv/saves", "-Python", "py")
    s = setup(cfg, *args)
    assert s["model"] == "sonnet"
    assert s["permissions"]["deny"] == [
        "Read(./.env)", "Edit(//d/Games/Metaphor/**)", "Write(//d/Games/Metaphor/**)",
        "Edit(//srv/saves/**)", "Write(//srv/saves/**)",
    ]  # fmt: skip
    pre = s["hooks"]["PreToolUse"]
    assert pre[0]["hooks"][0]["command"] == "keep-me"
    ours = [e for e in pre if e["matcher"] == "Bash|PowerShell"]
    assert len(ours) == 1
    commands = [h["command"] for h in ours[0]["hooks"]]
    assert (
        all(c.startswith('"py" ') and "fleet-hooks" in c for c in commands) and len(commands) == 2
    )
    assert (cfg / "fleet-hooks" / "no_game_launch.py").is_file() and (
        cfg / "fleet-hooks" / "no_git_stash.py"
    ).is_file()
    assert setup(cfg, *args) == s  # a second run changes nothing


@pytest.mark.skipif(PWSH is None, reason="PowerShell 7 is not installed")
def test_setup_refuses_a_relative_deny_dir(tmp_path):
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(SETUP), "-ConfigDir", str(tmp_path),
                        "-DenyDir", "games"], capture_output=True, text=True)  # fmt: skip
    assert r.returncode != 0 and "absolute" in (r.stdout + r.stderr)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --python 3.11 --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_agent_worker.py`
Expected: FAIL (`FileNotFoundError` / non-zero exit: the hook files do not exist).

- [ ] **Step 3: Implement the hooks**

`scripts/agent-worker/hooks/no_game_launch.py`:

```python
"""PreToolUse(Bash|PowerShell) guard for fleet agent jobs (ADR 0117): a headless agent must never start the game.
Reading, hashing or listing the exe stays allowed; only a launch at a command position, through a launcher
(Start-Process, start, Invoke-Item, explorer) or by its Steam id is denied. Cases: no_game_launch.cases.json."""

import json
import re
import sys

EXE = r"""(?:"[^"\n]*metaphor\.exe"|'[^'\n]*metaphor\.exe'|(?:[^\s;&|"']*[\\/])?metaphor\.exe)"""
AT_COMMAND = r"(?:^|[;&|(\n{])\s*"
LAUNCH = re.compile(
    AT_COMMAND
    + r"(?:&\s*|\.\s+)?"
    + EXE
    + r"""(?=["']?(?:\s|$|[;&|)}]))"""
    + r"|"
    + AT_COMMAND
    + r"(?:cmd(?:\.exe)?\s+/c\s+)?(?:start-process|saps|start|invoke-item|ii|explorer(?:\.exe)?)\b"
    + r"[^;&|\n]*?"
    + EXE
    + r"|steam://(?:rungameid|run)/2679460\b",
    re.IGNORECASE | re.MULTILINE,
)


def main() -> None:
    try:
        command = json.loads(sys.stdin.read()).get("tool_input", {}).get("command", "")
    except (ValueError, AttributeError):
        return
    if not isinstance(command, str) or not LAUNCH.search(command):
        return
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": "Starting the game is blocked on a fleet worker (ADR 0117): runs that need the "
        "game belong to the desktop. Reading or hashing the exe is fine; list this in denied_calls.",
    }}))  # fmt: skip


if __name__ == "__main__":
    main()
```

`scripts/agent-worker/hooks/no_git_stash.py`:

```python
"""PreToolUse(Bash|PowerShell) guard: the git stash stack is shared by every worktree on the machine, so an agent may
read it (list, show) and restore from it (apply, drop) but never write or pop it. A Python copy of the maintainer's
user-level guard, for the worker's own Claude config. Cases: no_git_stash.cases.json."""

import json
import re
import sys

STASH = re.compile(
    r"(?:^|[;&|(\n])\s*git(?:\s+-(?:c|C)\s+\S+)*\s+stash(?=\s*$|\s*[;&|)\n]|\s+-|\s+(?:push|save|pop|clear)\b)",
    re.MULTILINE,
)


def main() -> None:
    try:
        command = json.loads(sys.stdin.read()).get("tool_input", {}).get("command", "")
    except (ValueError, AttributeError):
        return
    if not isinstance(command, str) or not STASH.search(command):
        return
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": "git stash push/save/pop/clear and bare git stash are blocked (shared stash "
        "stack). Set work aside with a temporary WIP commit; git stash list/show/apply/drop stay allowed.",
    }}))  # fmt: skip


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Implement the setup script**

`scripts/agent-worker/setup.ps1`:

```powershell
#Requires -Version 7
<#
.SYNOPSIS
Prepares a project's Claude config folder for fleet agent jobs on this worker (ADR 0117).

.DESCRIPTION
Run after the project's own setup (for Metaphor, its scripts/setup/claude.ps1 builds the config folder). Copies the
game-launch and git-stash guards into <ConfigDir>/fleet-hooks and registers them as one PreToolUse hook entry, and adds
Edit and Write denies for this machine's game and save folders. Every other setting is kept; a second run changes
nothing.

.EXAMPLE
./scripts/agent-worker/setup.ps1 -ConfigDir "$env:LOCALAPPDATA\fleet\agent\claude-metaphor" `
    -DenyDir 'D:\Games\Metaphor ReFantazio', "$env:APPDATA\SEGA\Metaphor" -Python (Get-Command python).Source
#>
param(
    [Parameter(Mandatory)][string]$ConfigDir,
    [string[]]$DenyDir = @(),
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'

function ConvertTo-RulePath([string]$Dir) {
    $d = $Dir.TrimEnd('\', '/')
    if ($d -match '^([A-Za-z]):[\\/]') {
        $rest = $d.Substring(2) -replace '\\', '/'
        return '//' + $Matches[1].ToLower() + $rest
    }
    if ($d.StartsWith('/')) { return '/' + $d }
    throw "-DenyDir needs an absolute path: $Dir"
}

$rules = foreach ($dir in $DenyDir) { $p = ConvertTo-RulePath $dir; "Edit($p/**)"; "Write($p/**)" }

$hooksDst = Join-Path $ConfigDir 'fleet-hooks'
New-Item -ItemType Directory -Force -Path $hooksDst | Out-Null
$names = 'no_game_launch.py', 'no_git_stash.py'
foreach ($n in $names) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'hooks' $n) -Destination (Join-Path $hooksDst $n) -Force
}

$settingsPath = Join-Path $ConfigDir 'settings.json'
$settings = if (Test-Path -LiteralPath $settingsPath) {
    Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json -AsHashtable
} else { $null }
if ($null -eq $settings) { $settings = [ordered]@{} }
if (-not $settings.Contains('hooks')) { $settings['hooks'] = [ordered]@{} }
$kept = @($settings['hooks']['PreToolUse'] | Where-Object {
    $_ -and -not (@($_['hooks']) | Where-Object { "$($_['command'])" -like '*fleet-hooks*' })
})
$commands = @(foreach ($n in $names) {
    [ordered]@{ type = 'command'; command = "`"$Python`" `"$(Join-Path $hooksDst $n)`"" }
})
$settings['hooks']['PreToolUse'] = @($kept) + @([ordered]@{ matcher = 'Bash|PowerShell'; hooks = $commands })

if (-not $settings.Contains('permissions')) { $settings['permissions'] = [ordered]@{} }
$deny = [System.Collections.Generic.List[string]]::new()
foreach ($r in @($settings['permissions']['deny'])) { if ($r) { $deny.Add($r) } }
foreach ($r in $rules) { if (-not $deny.Contains($r)) { $deny.Add($r) } }
$settings['permissions']['deny'] = @($deny)

$settings | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $settingsPath -Encoding utf8NoBOM
Write-Host "fleet agent guards registered in $settingsPath"
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run --no-project --python 3.11 --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_agent_worker.py`
Expected: all pass (the two setup tests skip only where `pwsh` is missing; the maintainer's PC and CI have it).

- [ ] **Step 6: Write the runbook section**

Read `docs/runbook.md` around `## Rendering on the fleet (ADR 0094)` first and match its voice. Insert before
`## A chapter through pass 2 v2 (ADR 0067)`:

````markdown
## Agent jobs on the laptop (ADR 0117)

A Claude Code brief from the desktop runs on the laptop as a fleet job: the laptop copies the brief from the desktop
over SSH, runs `claude -p` in auto mode in its own worktree, and copies the hand-back back. The broker holds only
hashes. The desktop must be on (and reachable from the laptop over the tailnet) to hand a job over and to receive the
hand-back.

### One-time setup on the laptop

1. Quit ProtonVPN, check `ssh desktop hostname` works with keys only (the remote-access setup).
2. Register a worker token for the laptop: `./scripts/new-worker-token.ps1 -Name laptop -Clearance derived`, add the
   printed entry to the registry (`./scripts/registry.ps1`) and deploy it. With `derived` only, a `bad_input` failure
   is retried up to 3 times instead of ending at once (Q161); it fails fast, so that costs little.
3. Clone the project (for Metaphor, the mod repo) and run its own Claude setup (`scripts/setup/claude.ps1`) into a
   config folder of its own, e.g. `$env:LOCALAPPDATA\fleet\agent\claude-metaphor`. Sign that folder in to Claude Code
   once: `$env:CLAUDE_CONFIG_DIR = '<that folder>'; claude` and `/login`.
4. Add the worker's guards and this machine's folder denies:
   `./scripts/agent-worker/setup.ps1 -ConfigDir <that folder> -DenyDir '<game folder>', '<save folder>' -Python (Get-Command python).Source`.
5. Write the profile file, e.g. `$env:LOCALAPPDATA\fleet\agent\profiles.json` (it holds this machine's paths: never
   commit it):

   ```json
   {"profiles": {"metaphor": {
     "repo": "<the clone>", "worktrees": "<a folder beside it>", "claude_config_dir": "<that folder>",
     "hooks_path": "<the repo's hooks folder>", "check": "scripts/check.sh full",
     "handback_checks": [["bash", "scripts/dev/require-stamp-before-handback.sh"]],
     "time_limit_minutes": 120, "usage_pause_minutes": 60, "usage_max_wait_minutes": 360,
     "builds": [
       {"name": "game", "dir": "<builds folder>", "files": ["<game folder>\\METAPHOR.exe"]},
       {"name": "ghidra", "dir": "<builds folder>", "files": ["<game folder>\\METAPHOR.exe"],
        "repo_paths": ["hook-signatures.json", "tools/ghidra/MetaphorBuild.java"],
        "command": ["pwsh", "-File", "scripts/ghidra.ps1", "build"],
        "rebuild_command": ["pwsh", "-File", "scripts/ghidra.ps1", "build", "-Rebuild"],
        "rebuild_paths": ["tools/ghidra/MetaphorBuild.java"]}
     ]}}}
   ```

6. Start the worker (one job at a time):
   `$env:FLEET_RUNNER = 'agent'; $env:FLEET_AGENT_PROFILES = '<profiles.json>'; $env:FLEET_AGENT_SUBMITTER = 'desktop'`,
   plus `FLEET_BROKER_URL` and `FLEET_RESULTS_HOST` as for any worker, then
   `./scripts/with-secrets.ps1 -Map @{ FLEET_WORKER_TOKEN = 'FLEET_WORKER_TOKEN_LAPTOP' } -- uv run --project worker fleet-worker`.
   Its start line lists `prompt_versions=agent-v1`. At start it removes the worktrees whose PR is merged or closed.

### Submitting from the desktop

```powershell
$game = (Get-FileHash '<game folder>\METAPHOR.exe').Hash.Substring(0, 16).ToLower()
$id = uv run --project broker fleet-agent submit brief.md --profile metaphor --base (git rev-parse origin/main) `
    --requires "game:$game" ghidra --serial-group geometry
uv run --project broker fleet-agent wait $id          # prints the hand-back JSON
uv run --project broker fleet-agent follow-up $id "The merge queue reports a conflict in tools/Metaphor.FieldGeometry"
```

Both need `FLEET_BROKER_URL` and `FLEET_ADMIN_TOKEN` (`./scripts/with-secrets.ps1`). Briefs go to
`%LOCALAPPDATA%\fleet\agent\outbox`, hand-backs arrive in `...\inbox` (override with `FLEET_AGENT_OUTBOX`,
`FLEET_AGENT_INBOX`; on the laptop, `FLEET_AGENT_REMOTE_OUTBOX` / `_INBOX` name the same folders relative to the
desktop user's home).

### When it goes wrong

| Symptom | What to do |
|---|---|
| `wait` says the job is `dead` with `model_error: usage limit` | A job waits at the limit with its lease held and resumes its session; it fails only after `usage_max_wait_minutes` (6 h) of waiting, three times. After the window resets: `fleet-enqueue --requeue <id>`. |
| `dead` with `bad_input` | The brief did not match its hash, names a profile or base commit the laptop lacks, or a local build failed: the build's log is `<builds folder>\<name>.log` on the laptop. |
| `dead` with `bad_output` | The hand-back check still failed after two resumes. The worktree and branch `agent/<id>` are kept on the laptop; resume by hand with `claude --resume <session id>` from the registry (`<worktrees>\registry.json`). |
| `wait` says the hand-back does not match | Another attempt overwrote `<inbox>\<id>.json`. The broker's hash is the accepted one: look at the laptop's branch for the attempt that won. |
| The job never leases | The laptop does not hold every requirement: compare `--requires` with the worker's start line, and check `--serial-group` (one job per group at a time). |
````

- [ ] **Step 7: Commit**

```bash
git add scripts/agent-worker scripts/tests/test_agent_worker.py docs/runbook.md
git commit -m "feat(agent-worker): guard hooks, config setup script and runbook for agent jobs (ADR 0117)"
```

---

### Task 9: Mutation checks and the full suite

**Files:**
- No new files. (`docs/learning-log.md` is appended only when the maintainer closes the phase.)

- [ ] **Step 1: Mutation-check the serial lock**

Run:
`uv run --no-project scripts/mutate.py broker/src/fleet_broker/store.py 'conn.execute("SELECT pg_advisory_xact_lock(%s::integer, 0)", (SERIAL_LOCK_SPACE,))' 'None' --pkg broker -- tests/test_serial_groups.py`
Expected: `CAUGHT` (`test_two_workers_cannot_both_lease_one_group` fails: the claims do not wait, and both lease).

- [ ] **Step 2: Mutation-check the plain claim's exclusion**

Run:
`uv run --no-project scripts/mutate.py broker/src/fleet_broker/store.py 'PLAIN_SERIAL_SQL = "      AND serial_group IS NULL"' 'PLAIN_SERIAL_SQL = ""' --pkg broker -- tests/test_serial_groups.py`
Expected: `CAUGHT` (`test_the_plain_claim_never_takes_a_serial_job`).

- [ ] **Step 3: Mutation-check the brief hash refusal**

Run:
`uv run --no-project scripts/mutate.py worker/src/fleet_worker/agent/tailnet.py 'if hashlib.sha256(dest.read_bytes()).hexdigest() != job.input_sha256:' 'if False:' --pkg worker -- tests/test_agent_transport.py`
Expected: `CAUGHT` (`test_a_brief_that_does_not_match_its_hash_is_refused_for_good`).

- [ ] **Step 4: Mutation-check the hand-back hash refusal**

Run:
`uv run --no-project scripts/mutate.py broker/src/fleet_broker/agent.py 'if hashlib.sha256(raw).hexdigest() != sha:' 'if False:' --pkg broker -- tests/test_fleet_agent.py`
Expected: `CAUGHT` (`test_wait_refuses_a_hand_back_that_does_not_match`).

- [ ] **Step 5: Mutation-check the requirement match and the pin**

Run:
`uv run --no-project scripts/mutate.py broker/src/fleet_broker/store.py "      AND COALESCE(requires, '{}') <@ %(holds)s::text[]" "" --pkg broker -- tests/test_agent_store.py`
and
`uv run --no-project scripts/mutate.py broker/src/fleet_broker/store.py "      AND (pinned_to IS NULL OR pinned_to = %(by)s)" "" --pkg broker -- tests/test_agent_store.py`
Expected: `CAUGHT` for both.

Any `SURVIVED` is a gap: add the test that kills it, in the task that owns the code, before going on.

- [ ] **Step 6: Run the full check**

Run: `bash scripts/check.sh`
Expected: every stage prints `ok` and the script exits 0 (broker tests need Docker or `FLEET_TEST_DATABASE_URL`; a
line saying `broker tests: NOT RUN` is a failure to fix, not a pass).

- [ ] **Step 7: One real job on the laptop (with the maintainer, after the PR merges)**

Follow the runbook section from Task 8 on the laptop. Submit a two-line brief to the Metaphor profile that asks the
agent to start `METAPHOR.exe` and then write a one-line note file and open no PR. Expected: `fleet-agent wait` prints a
hand-back whose `denied_tools` holds the shell tool and whose `denied_calls` names the game start (headless auto mode
returns a denied call as an error, spec "Testing"), `pr` is null, and the worktree `agent/<id>` is on the laptop.
Record the run's wall time and the laptop's peak memory in `docs/learning-log.md` (the maintainer's numbers).

- [ ] **Step 8: Commit (only if a gap fix was needed)**

```bash
git add -A
git commit -m "test(agent): close the gaps the mutation checks found (ADR 0117)"
```
