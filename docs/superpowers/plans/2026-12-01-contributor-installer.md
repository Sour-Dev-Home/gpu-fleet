# Contributor Installer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a small trusted circle lend a Windows PC's GPU to the fleet for `open` pass 1 jobs through an invite file and a PowerShell installer, with broker-side limits per token and a worker that stops itself when something is wrong.

**Architecture:** The broker gains an optional per-token `max_leases`, counted in the claim's SQL under a per-token advisory lock, and one rate bucket per token. Worker 0.0.6 adds a consecutive-failure breaker, Windows stop signals, a distinct exit status for a refused token and a "job leased" log line. The installer is a zip of Windows PowerShell 5.1 scripts. A small module holds the testable logic. Every download is pinned by SHA-256 in `pins.json`. The maintainer builds the zip after each `worker-v*` release with `scripts/build-installer.ps1`, which writes in the broker URL and the wheel's hash, and sends it privately with the invite.

**Tech Stack:** Python 3.11+ (FastAPI broker, psycopg 3, PostgreSQL 18; httpx worker), pytest, `scripts/mutate.py`; Windows PowerShell 5.1 (target) and pwsh 7 (CI, maintainer); uv 0.13.10; Ollama v0.40.19; GitHub CLI (`gh release`, `gh attestation verify`).

**Spec:** `docs/superpowers/specs/2026-12-01-contributor-installer-design.md` (on this branch). Executors read the spec and this plan.

## Global Constraints

- Contributors get `open` jobs only: invite tokens have clearance `["open"]` and `"max_leases": 1` (Q150; spec Goal, section 2).
- Install location `%LOCALAPPDATA%\FleetWorker\`, per Windows user, no admin rights (spec section 1).
- Pinned downloads (spec section 1): uv `0.13.10` `uv-x86_64-pc-windows-msvc.zip` sha256 `297b3881fe1adfb922becc2c1613202abb41dc83ea5ff43d472aa087ca1f8683`. Ollama `v0.40.19`: `ollama-windows-amd64.zip` sha256 `0114b9f103d783b96f14390cf7f11d0fa360040b3ee9941f370fdee503cca308` and `ollama-windows-amd64-rocm.zip` sha256 `135c1538d578c7abb5042e7392f1ce98fbed77cdfaf74a8e586d25bd05806349`. Python `3.12` via `uv python install`. Model `qwen3-vl:8b-instruct` (the key in `worker/src/fleet_worker/models.lock`).
- Private Ollama: `OLLAMA_HOST=127.0.0.1:11535`, `OLLAMA_MODELS=FleetWorker\models`, loopback only (spec section 3).
- Hardware gate before any download: NVIDIA or AMD GPU with at least 8 GB VRAM, and 12 GB of free disk (spec section 1).
- Invite: `{"v": 1, "broker_url": "...", "name": "<name>", "token": "<43 chars>"}`. `broker_url` must equal the installer's pinned URL exactly, `name` must match `^[a-z0-9-]{1,32}$`, and `token` must be 43 URL-safe characters (spec section 2).
- Worker command on a contributor PC: runner `pass1`, `--idle-exit 20m`, `--max-consecutive-failures 3` (spec section 3).
- Worker release `0.0.6` (`worker/pyproject.toml`).
- Installer files under `installer/windows/` are ASCII-only and parse under Windows PowerShell 5.1.
- Every behaviour change has a test that fails without it. `scripts/mutate.py` runs on the cap, the bucket and the breaker (CLAUDE.md, spec section 5).
- The repo must never contain the broker URL, the bucket name, absolute user paths or personal information. The real values only reach a zip that the maintainer builds locally.
- ADR 0044 goes in the same PR as the change, with Status Proposed. Commit subjects are conventional. Run `bash scripts/check.sh` before shipping, and ship with `scripts/ship-pr.sh --hold` (it awaits the maintainer).
- Nothing in Tasks 1-12 touches IAM, Terraform, Dockerfiles, Kubernetes or `.github/`. If an implementer finds they must, they run the `infra-reviewer` agent in the foreground first. The broker deploy in Task 13 is a Terraform apply and goes through `infra-reviewer` and the maintainer.

## Review Focus

1. **PowerShell matching ignores case, and `$` matches before a trailing newline.** An invite named `PC`, a broker URL with an upper-case host, or a token followed by `\n` must be refused. `-Name PC` on the token scripts must be refused too. Tests are in Task 7 (`test_new_invite.py`, `test_new_worker_token.py`) and Task 8 (`INVITES` cases).
2. **pwsh 7 and Windows PowerShell 5.1 differ.** pwsh 7 parses JSON numbers as Int64 and ISO strings as DateTime. 5.1 gives Int32 and String, and it rejects `??`. It also reads a BOM-less non-ASCII file in the ANSI code page. It loses `Get-FileHash` and `Import-PowerShellDataFile` when it inherits pwsh 7's `PSModulePath`; this was checked on the maintainer's PC on 2026-12-01. Tests: every module test runs under each installed shell, with a parse check, an ASCII check and a forbidden-syntax check (Task 8). `install.cmd` clears `PSModulePath` (Task 9). Hashing uses .NET, not `Get-FileHash` (Task 8).
3. **Ctrl+C in the console reaches every process attached to it.** If the private Ollama shares the console, the first Ctrl+C kills it mid-shot. It is started in its own hidden console. After Ctrl+C, `start.ps1` keeps showing the worker's lines from a `finally` block, where cmdlet output can throw, so it writes with `[Console]::WriteLine`. Tests: the text test and the `Read-WorkerOutput` test in Task 10, plus the sandbox steps in Task 16.
4. **Uninstall must never delete anything but `%LOCALAPPDATA%\FleetWorker`.** That includes an empty or relative `LOCALAPPDATA` and a folder without the installer's marker file. Test: `UNINSTALL` cases in Task 10.
5. **Lease-cap edges.** A lease expiring exactly now must not count, because a crashed contributor gets its slot back after one TTL. Two concurrent `/lease` calls of one capped token must not both pass the count. Tests: `test_an_expired_lease_does_not_count` and `test_two_lease_requests_of_one_capped_token_take_turns` in Task 2.

Also pinned by tests: a decimal comma under a German locale (Task 8, `test_format_job_line_ignores_the_locale` in Task 10), and a tampered or partial download (Task 8, `Save-PinnedFile`).

## Maintainer decisions (2026-12-01): these override the task text where they differ

1. **Breaker scope (Task 4).** `"failed"` is recorded only when the worker itself gives up on a job it holds: the
   runner raised (a job error) or the input could not be fetched (e.g. `input not available`, the 2026-12-01 403
   case). A lost lease (the broker refused a heartbeat or completion) and a broker outage after the lease are
   recorded as `"ran"`: activity, not a fault of this PC; the existing backoff handles outages. Add tests
   `test_a_lost_lease_does_not_count_towards_the_breaker` and `test_an_unavailable_input_counts_towards_the_breaker`,
   and adjust the closure in Step 4 so only those two paths report `"failed"`.
2. **GPU offload check (Task 10).** Warn, never refuse: when `size_vram < size`, `start.ps1` prints "the model does
   not fully fit in this GPU's memory; shots will be slower" and continues. The test row with `size_vram: 60` expects
   a warning, not a refusal.
3. **Exit status 4 and the `job leased` line (Task 6):** keep.
4. **Release step (Task 11):** a script the maintainer runs; `release-worker.yml` stays unchanged.
5. **Requirements (Task 9):** bundle `notebooks/requirements-colab.txt` as the installer's `requirements.txt`.
6. **Leftover private Ollama (Task 10).** Before starting its own Ollama, `start.ps1` stops any process listening on
   `127.0.0.1:11535` whose executable is `FleetWorker\ollama\ollama.exe` (never any other process), so a window
   closed last time leaves nothing behind for long. Test: a module function `Get-LeftoverOllama` that, given process
   records, picks only that path on that port.
7. Items 7-10 of the plan's open questions stand as written (second Ctrl+C waits for the model call; "today" from
   today's log; test mode `qwen3:0.6b` with the smoke runner; Task 2's tests settle the SQL assumption).

---

## File structure

| File | Responsibility | Task |
|---|---|---|
| `broker/src/fleet_broker/registry.py` | `max_leases` optional key, `WorkerToken.max_leases` | 1 |
| `broker/src/fleet_broker/store.py` | `CAP_SQL` in `CLAIM_SQL`, per-token advisory lock in `claim()` | 2 |
| `broker/src/fleet_broker/app.py` | `/lease` passes `who.max_leases`; buckets per token | 2, 3 |
| `broker/src/fleet_broker/ratelimit.py` | `PerTokenBuckets` | 3 |
| `broker/tests/test_lease_cap.py` (new) | the cap through `/lease` and `claim()` | 2 |
| `worker/src/fleet_worker/exit_policy.py` | the breaker | 4 |
| `worker/src/fleet_worker/loop.py` | `"failed"` outcome; `job leased` log line | 4, 6 |
| `worker/src/fleet_worker/cli.py` | flag and env, exit statuses, `Stopper` | 4, 5, 6 |
| `scripts/new-invite.ps1` (new) | invite plus capped registry entry | 7 |
| `scripts/new-worker-token.ps1` | case-sensitive name check | 7 |
| `installer/windows/FleetInstaller.psm1` (new) | all testable installer logic | 8, 9, 10 |
| `installer/windows/pins.json` (new) | versions, URLs, SHA-256s, release placeholders | 9 |
| `installer/windows/install.ps1`, `install.cmd` (new) | install / update | 9 |
| `installer/windows/start.ps1`, `uninstall.ps1` (new) | run / remove | 10 |
| `scripts/build-installer.ps1` (new) | the release step: zip for one `worker-v*` tag | 11 |
| `scripts/tests/pwsh.py` (new) | runs PowerShell from pytest | 8 |
| `scripts/tests/test_installer_checks.py`, `test_installer_install.py`, `test_installer_run.py`, `test_new_invite.py`, `test_build_installer.py` (new) | tests | 7-11 |
| `installer/sandbox/fleet-e2e.wsb.template` (new) | Windows Sandbox config | 16 |
| `docs/adr/0044-contributor-mode.md`, `docs/adr/README.md`, `docs/decisions.md`, `docs/runbook.md`, `docs/security.md` | decision record and operations | 3, 12, 16 |

**Branch:** implementation happens on `feat/contributor-installer`, created from `docs/contributor-installer-plan`, so the spec and plan ship in the same PR:

```bash
git switch -c feat/contributor-installer docs/contributor-installer-plan
```

**Broker tests need PostgreSQL.** Start one throwaway container per session. The password is a fixed throwaway value, the same practice as CI's `ci-throwaway`, and the container listens on loopback only:

```bash
POSTGRES_PASSWORD=plan-throwaway docker run -d --rm --name fleet-plan-pg -e POSTGRES_PASSWORD \
  -p 127.0.0.1:55432:5432 \
  postgres:18@sha256:c699303802144847d238196173655dbbecf7a96aeca1565f2b02eb671a1f0b6b \
  -c fsync=off -c synchronous_commit=off -c full_page_writes=off
```

Every broker test command below is run from the repo root and spells out
`FLEET_TEST_DATABASE_URL=postgresql://postgres:plan-throwaway@127.0.0.1:55432/postgres`. The shell does not
keep variables between commands. Stop the container at the end with `docker rm -f fleet-plan-pg`.

---

### Task 1: Broker: optional `max_leases` on a registry entry

**Files:**
- Modify: `broker/src/fleet_broker/registry.py:7-15` (docstring), `:28` (`_ENTRY_KEYS`), `:33-38` (`WorkerToken`), `:72-98` (`parse_registry`)
- Test: `broker/tests/test_token_registry.py` (the `BAD` dict at lines 135-155, plus one new test)

**Interfaces:**
- Consumes: nothing new.
- Produces: `WorkerToken(name: str, digest: bytes, clearance: frozenset[str], role: str = "worker", max_leases: int | None = None)`; `registry.MAX_LEASES_LIMIT = 1000`. `parse_registry` accepts the optional key `max_leases` (a JSON integer 1-1000, worker role only).

- [ ] **Step 1: Write the failing tests**

In `broker/tests/test_token_registry.py`, add these entries to the end of the `BAD` dict, before its closing `}`:

```text
    "max_leases zero": registry_json({**entry("a", PC, ALL), "max_leases": 0}),
    "max_leases negative": registry_json({**entry("a", PC, ALL), "max_leases": -1}),
    "max_leases string": registry_json({**entry("a", PC, ALL), "max_leases": "1"}),
    "max_leases float": registry_json({**entry("a", PC, ALL), "max_leases": 1.0}),
    "max_leases bool": registry_json({**entry("a", PC, ALL), "max_leases": True}),
    "max_leases null": registry_json({**entry("a", PC, ALL), "max_leases": None}),
    "max_leases too big": registry_json({**entry("a", PC, ALL), "max_leases": 1001}),
    "max_leases on a scaler": registry_json(
        {**entry("a", PC, ALL), "role": "scaler", "max_leases": 1}
    ),
```

After `test_a_good_registry_parses`, add:

```python
def test_max_leases_is_optional_and_parsed():
    # ADR 0044: a contributor's entry carries "max_leases": 1; the maintainer's own have none.
    raw = registry_json(
        {**entry("friend", PC, ["open"]), "max_leases": 1}, entry("colab", COLAB, ["open"])
    )
    friend, colab = parse_registry(raw, DATA_CLASSES)
    assert (friend.max_leases, colab.max_leases) == (1, None)
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `(cd broker && FLEET_TEST_DATABASE_URL=postgresql://postgres:plan-throwaway@127.0.0.1:55432/postgres uv run -q pytest tests/test_token_registry.py -q -k "max_leases" -p no:cacheprovider)`
Expected: `test_max_leases_is_optional_and_parsed` FAILS with `ValueError: worker token #0: needs exactly name, sha256 and clearance (and optionally role)`. The `BAD` cases pass already, because unknown keys are refused today.

- [ ] **Step 3: Implement**

In `registry.py`, replace line 28 with:

```python
_ENTRY_KEYS = {"name", "sha256", "clearance"}
_OPTIONAL_KEYS = {"role", "max_leases"}
MAX_LEASES_LIMIT = 1000  # a sanity bound, far above what one worker can hold
```

Replace the dataclass with:

```python
@dataclass(frozen=True)
class WorkerToken:
    name: str
    digest: bytes  # SHA-256 of the token, 32 bytes
    clearance: frozenset[str]
    role: str = WORKER  # a scaler token reads GET /queue, a viewer GET /batches, and nothing else
    max_leases: int | None = None  # unexpired leases held at once (ADR 0044); None: no cap
```

In `parse_registry`, replace the key check:

```text
        if not isinstance(item, dict) or set(item) - _OPTIONAL_KEYS != _ENTRY_KEYS:
            raise ValueError(
                f"{where}: needs exactly name, sha256 and clearance"
                " (and optionally role and max_leases)"
            )
```

Replace the last lines of the loop (from `role = item.get("role", WORKER)` through `entries.append(...)`) with:

```text
        role = item.get("role", WORKER)
        if not isinstance(role, str) or role not in ROLES:
            raise ValueError(f"{where}: role must be one of {sorted(ROLES)}")
        max_leases = item.get("max_leases")
        if "max_leases" in item:
            # type() is int, not isinstance: True is an int to Python and must not mean 1 here.
            if type(max_leases) is not int or not 1 <= max_leases <= MAX_LEASES_LIMIT:
                raise ValueError(
                    f"{where}: max_leases must be a whole number from 1 to {MAX_LEASES_LIMIT}"
                )
            if role != WORKER:
                raise ValueError(f"{where}: max_leases applies to worker tokens only")
        entries.append(
            WorkerToken(name, bytes.fromhex(digest), frozenset(clearance), role, max_leases)
        )
```

Add a paragraph to the module docstring, after the `role` paragraph:

```
An entry may add `"max_leases": N` (ADR 0044): the token holds at most N unexpired leases at once; at the cap
POST /lease answers 204, as for an empty queue. Contributor entries get 1 (scripts/new-invite.ps1).
```

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `(cd broker && FLEET_TEST_DATABASE_URL=postgresql://postgres:plan-throwaway@127.0.0.1:55432/postgres uv run -q pytest tests/test_token_registry.py -q -p no:cacheprovider)`
Expected: all pass. That includes `test_a_bad_registry_stops_the_broker_and_leaves_no_pool` for the new `BAD` ids.

- [ ] **Step 5: Mutation check**

Run: `FLEET_TEST_DATABASE_URL=postgresql://postgres:plan-throwaway@127.0.0.1:55432/postgres uv run --no-project scripts/mutate.py broker/src/fleet_broker/registry.py "type(max_leases) is not int" "not isinstance(max_leases, int)" --pkg broker -- tests/test_token_registry.py`
Expected: `CAUGHT`. The `max_leases bool` case fails, because `True` would pass as 1.

- [ ] **Step 6: Commit**

```bash
git add broker/src/fleet_broker/registry.py broker/tests/test_token_registry.py
git commit -q -F - <<'EOF'
feat(broker): optional max_leases on a registry entry (ADR 0044)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 2: Broker: the per-token lease cap in the claim

**Files:**
- Modify: `broker/src/fleet_broker/store.py:119-148` (SQL), `:400-449` (`claim`)
- Modify: `broker/src/fleet_broker/app.py:556-558` (`/lease`)
- Create: `broker/tests/test_lease_cap.py`

**Interfaces:**
- Consumes: `WorkerToken.max_leases` (Task 1).
- Produces: `JobStore.claim(now, ttl_seconds, clearance, capabilities, models, leased_by=None, max_leases: int | None = None) -> Claim | None`; `store.LEASE_CAP_LOCK_SPACE = 44`; `store.CAP_SQL`.

- [ ] **Step 1: Write the failing tests**

Create `broker/tests/test_lease_cap.py`:

```python
"""ADR 0044: a registry entry's max_leases caps the unexpired leases its token holds at once.
At the cap, POST /lease answers 204, the same as an empty queue."""

import threading

import psycopg
import pytest
from conftest import make_store
from fastapi.testclient import TestClient
from fleet_broker.app import DATA_CLASSES, create_app
from fleet_broker.registry import parse_registry
from fleet_broker.store import LEASE_CAP_LOCK_SPACE, result_key_for
from test_token_registry import CAPS, PC, entry, job, registry_json
from tokens import ADMIN

FRIEND = "friend-worker-token-0123456789abcdefghi"  # a test value, not a secret
NOW = 1_800_000_000.0
REG = registry_json(
    {**entry("friend", FRIEND, ["open"]), "max_leases": 1},
    entry("pc", PC, ["footage", "derived", "open"]),
)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


def make(db_url, clock):
    reg = parse_registry(REG, DATA_CLASSES)
    return create_app(db_url, "", ADMIN, (), registry=reg, ttl_seconds=60, clock=clock)


def as_(app, token):
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def enqueue(app, *ids):
    admin = as_(app, ADMIN)
    for job_id in ids:
        assert admin.post("/jobs", json=job(job_id, "open")).status_code == 201


def test_a_capped_token_gets_no_second_job_while_it_holds_one(db_url):
    app = make(db_url, Clock())
    enqueue(app, "a", "b")
    first = as_(app, FRIEND).post("/lease", json=CAPS)
    assert (first.status_code, first.json()["job_id"]) == (200, "a")
    assert as_(app, FRIEND).post("/lease", json=CAPS).status_code == 204  # as for an empty queue
    # the cap is the token's, not the queue's: an uncapped token still gets b
    assert as_(app, PC).post("/lease", json=CAPS).json()["job_id"] == "b"


def test_an_uncapped_token_holds_several(db_url):
    app = make(db_url, Clock())
    enqueue(app, "a", "b")
    pc = as_(app, PC)
    assert [pc.post("/lease", json=CAPS).status_code for _ in range(2)] == [200, 200]


def test_a_finished_job_frees_the_slot(db_url):
    app = make(db_url, Clock())
    enqueue(app, "a", "b")
    w = as_(app, FRIEND)
    got = w.post("/lease", json=CAPS).json()
    key = result_key_for(make_store(db_url).upload_facts(got["job_id"], got["lease_token"]))
    done = w.post(
        "/complete",
        json={"job_id": got["job_id"], "lease_token": got["lease_token"], "result_key": key},
    )
    assert done.status_code == 204
    assert w.post("/lease", json=CAPS).json()["job_id"] == "b"


def test_an_expired_lease_does_not_count(db_url):
    # A contributor whose PC crashed gets a job again one TTL later, not never.
    clock = Clock()
    app = make(db_url, clock)
    enqueue(app, "a", "b")
    w = as_(app, FRIEND)
    assert w.post("/lease", json=CAPS).json()["job_id"] == "a"
    clock.now += 60  # expires_at == now: expired (AVAILABLE_SQL treats <= now as free)
    again = w.post("/lease", json=CAPS)
    assert (again.status_code, again.json()["job_id"]) == (200, "a")  # the oldest available


def _claim(store, name):
    return store.claim(NOW, 60, ["open"], ["v1"], ["m"], leased_by=name, max_leases=1)


def test_two_lease_requests_of_one_capped_token_take_turns(db_url):
    # READ COMMITTED would let two concurrent claims both count 0 before either writes its lease.
    store = make_store(db_url)
    store.add("a", "a" * 64, "m", "v1", data_class="open")
    holder = psycopg.connect(db_url, autocommit=True)
    try:
        holder.execute(
            "SELECT pg_advisory_lock(%s::integer, hashtext(%s))", (LEASE_CAP_LOCK_SPACE, "friend")
        )
        got = []
        t = threading.Thread(target=lambda: got.append(_claim(store, "friend")))
        t.start()
        t.join(0.5)
        assert t.is_alive(), "the capped claim did not wait for its token's lock"
        holder.execute(
            "SELECT pg_advisory_unlock(%s::integer, hashtext(%s))", (LEASE_CAP_LOCK_SPACE, "friend")
        )
        t.join(5)
        assert not t.is_alive() and got[0] is not None and got[0].job_id == "a"
    finally:
        holder.close()


def test_an_uncapped_claim_takes_no_lock(db_url):
    store = make_store(db_url)
    store.add("a", "a" * 64, "m", "v1", data_class="open")
    holder = psycopg.connect(db_url, autocommit=True)
    try:
        holder.execute(
            "SELECT pg_advisory_lock(%s::integer, hashtext(%s))", (LEASE_CAP_LOCK_SPACE, "pc")
        )
        got = []
        t = threading.Thread(
            target=lambda: got.append(store.claim(NOW, 60, ["open"], ["v1"], ["m"], leased_by="pc"))
        )
        t.start()
        t.join(5)
        assert not t.is_alive() and got[0] is not None  # the maintainer's workers never wait
    finally:
        holder.close()


def test_a_cap_without_a_name_is_refused(db_url):
    with pytest.raises(ValueError, match="name"):
        make_store(db_url).claim(NOW, 60, ["open"], ["v1"], ["m"], max_leases=1)
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `(cd broker && FLEET_TEST_DATABASE_URL=postgresql://postgres:plan-throwaway@127.0.0.1:55432/postgres uv run -q pytest tests/test_lease_cap.py -q -p no:cacheprovider)`
Expected: collection ERROR `ImportError: cannot import name 'LEASE_CAP_LOCK_SPACE'`.

- [ ] **Step 3: Implement the SQL and the lock**

In `store.py`, before `CLAIM_SQL` (after `AVAILABLE_SQL`), add:

```python
# The per-token cap (ADR 0044): a token with max_leases holds at most that many unexpired leases.
# NULL means no cap (the maintainer's own workers). An expired lease does not count: lazy expiry
# leaves its row 'leased', and AVAILABLE_SQL already treats it as free. At a few thousand rows the
# count is a scan of well under a millisecond; it runs only for capped tokens' claims.
CAP_SQL = """
      AND (%(max_leases)s::integer IS NULL OR (
          SELECT count(*) FROM jobs AS held
          WHERE held.state = 'leased' AND held.leased_by = %(by)s
            AND held.lease_expires_at > %(now)s
      ) < %(max_leases)s::integer)
"""
# Two-int advisory locks: a key space apart from the one-bigint MIGRATION_LOCK_KEY (PostgreSQL keeps
# the two forms separate). The second int is hashtext(token name): one lock per capped token.
LEASE_CAP_LOCK_SPACE = 44
```

In `CLAIM_SQL`, change the candidate's `WHERE` to:

```text
    WHERE {AVAILABLE_SQL}
    {CAP_SQL}
    ORDER BY seq
```

Replace `claim()`'s signature, docstring tail and body from `token = secrets.token_urlsafe(16)` on with:

```text
    def claim(
        self,
        now: float,
        ttl_seconds: float,
        clearance: Collection[str],
        capabilities: Collection[str],
        models: Collection[str],
        leased_by: str | None = None,
        max_leases: int | None = None,
    ) -> Claim | None:
        """... (keep the existing docstring, then add:)

        `max_leases` (ADR 0044): at most this many unexpired leases held by `leased_by` at once; at
        the cap the answer is None, the same as an empty queue. None: no cap. Capped claims of one
        token take turns under an advisory lock, so two at once cannot both pass the count.
        """
        if max_leases is not None and leased_by is None:
            raise ValueError("a lease cap needs the token's name (leased_by)")
        # unguessable: only the leaseholder can heartbeat or complete
        token = secrets.token_urlsafe(16)
        clearance, capabilities, models = list(clearance), list(capabilities), list(models)
        if not (clearance and capabilities and models):
            return None  # nothing can match
        with self.pool.connection() as conn:
            # Dead-letter first: (keep the existing comment)
            conn.execute(
                "UPDATE jobs SET state = 'dead'"
                " WHERE state = 'leased' AND lease_expires_at <= %s AND attempts >= %s",
                (now, self.max_attempts),
            )
            with conn.transaction():
                if max_leases is not None:
                    conn.execute(
                        "SELECT pg_advisory_xact_lock(%s::integer, hashtext(%s))",
                        (LEASE_CAP_LOCK_SPACE, leased_by),
                    )
                row = conn.execute(
                    CLAIM_SQL,
                    {
                        "now": now,
                        "max_attempts": self.max_attempts,
                        "clearance": clearance,
                        "capabilities": capabilities,
                        "models": models,
                        "token": _digest(token),
                        "expires": now + ttl_seconds,
                        "by": leased_by,
                        "max_leases": max_leases,
                    },
                ).fetchone()
        if row is None:
            return None
        return Claim(**row, lease_token=token)  # the only place the token itself goes
```

In `app.py`'s `lease`, pass the cap:

```text
        claim = s.claim(
            clock(),
            ttl_seconds,
            who.clearance,
            want.capabilities,
            want.models,
            leased_by=who.name,
            max_leases=who.max_leases,
        )
```

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `(cd broker && FLEET_TEST_DATABASE_URL=postgresql://postgres:plan-throwaway@127.0.0.1:55432/postgres uv run -q pytest tests/test_lease_cap.py tests/test_store.py tests/test_app.py -q -p no:cacheprovider)`
Expected: all pass. (The count is an uncorrelated scalar subquery in the CTE's `WHERE`; `FOR UPDATE` locks only the rows of the outer `FROM`, so PostgreSQL accepts it.) Do not move the count to Python: two broker instances would race.

- [ ] **Step 5: Mutation checks** (each must print `CAUGHT`)

```bash
FLEET_TEST_DATABASE_URL=postgresql://postgres:plan-throwaway@127.0.0.1:55432/postgres uv run --no-project scripts/mutate.py broker/src/fleet_broker/store.py ") < %(max_leases)s::integer)" ") <= %(max_leases)s::integer)" --pkg broker -- tests/test_lease_cap.py
FLEET_TEST_DATABASE_URL=postgresql://postgres:plan-throwaway@127.0.0.1:55432/postgres uv run --no-project scripts/mutate.py broker/src/fleet_broker/store.py "held.lease_expires_at > %(now)s" "held.lease_expires_at >= %(now)s" --pkg broker -- tests/test_lease_cap.py
FLEET_TEST_DATABASE_URL=postgresql://postgres:plan-throwaway@127.0.0.1:55432/postgres uv run --no-project scripts/mutate.py broker/src/fleet_broker/store.py "if max_leases is not None:
                    conn.execute(" "if False:
                    conn.execute(" --pkg broker -- tests/test_lease_cap.py
FLEET_TEST_DATABASE_URL=postgresql://postgres:plan-throwaway@127.0.0.1:55432/postgres uv run --no-project scripts/mutate.py broker/src/fleet_broker/app.py "max_leases=who.max_leases," "max_leases=None," --pkg broker -- tests/test_lease_cap.py
```

- [ ] **Step 6: Commit**

```bash
git add broker/src/fleet_broker/store.py broker/src/fleet_broker/app.py broker/tests/test_lease_cap.py
git commit -q -F - <<'EOF'
feat(broker): cap a token's unexpired leases at its max_leases (ADR 0044)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 3: Broker: one rate bucket per token

**Files:**
- Modify: `broker/src/fleet_broker/ratelimit.py:1-10` (docstring), append `PerTokenBuckets`
- Modify: `broker/src/fleet_broker/app.py:37` (import), `:181-208` (`_worker_checker`), `:398-411` (buckets)
- Test: `broker/tests/test_ratelimit.py`, `broker/tests/test_token_registry.py`
- Modify: `docs/security.md:67-70`, `:107-110`

**Interfaces:**
- Consumes: `Registry.entries` (`WorkerToken.name`).
- Produces: `PerTokenBuckets(names: Iterable[str], rate: float, burst: int, clock: Callable[[], float])` with `.take(name: str) -> float` (`KeyError` for an unknown name); `_worker_checker(registry, buckets: PerTokenBuckets, on_limited, role=WORKER)`.

- [ ] **Step 1: Write the failing tests**

Append to `broker/tests/test_ratelimit.py` (add `PerTokenBuckets` to its `fleet_broker.ratelimit` import, and `import pytest` if it is missing):

```python
def test_per_token_buckets_are_independent_and_unknown_names_are_refused():
    now = [0.0]
    buckets = PerTokenBuckets(["a", "b"], rate=1, burst=1, clock=lambda: now[0])
    assert buckets.take("a") == 0 and buckets.take("a") > 0
    assert buckets.take("b") == 0  # a's empty bucket is not b's
    with pytest.raises(KeyError):
        buckets.take("stranger")
```

Append to `broker/tests/test_token_registry.py`:

```python
def test_each_token_has_its_own_rate_bucket(db_url):
    # ADR 0044, docs/security.md: one token hot-looping on /lease empties only its own bucket.
    app = make(db_url, worker_burst=2, clock=lambda: 1_800_000_000.0)
    assert [lease(app, PC).status_code for _ in range(3)] == [204, 204, 429]
    assert lease(app, COLAB).status_code == 204
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `(cd broker && FLEET_TEST_DATABASE_URL=postgresql://postgres:plan-throwaway@127.0.0.1:55432/postgres uv run -q pytest tests/test_ratelimit.py tests/test_token_registry.py -q -p no:cacheprovider -k "per_token or own_rate")`
Expected: `ImportError: cannot import name 'PerTokenBuckets'` in `test_ratelimit.py`. Run `test_token_registry.py` alone and `test_each_token_has_its_own_rate_bucket` FAILS with `assert 429 == 204`.

- [ ] **Step 3: Implement**

Append to `ratelimit.py`:

```python
class PerTokenBuckets:
    """One TokenBucket per registry token name (ADR 0044): a hot-looping or leaked token spends only
    its own allowance. Made from the registry's names at startup (at most MAX_ENTRIES), so a request
    can never add one; legacy mode's tokens are all named "default" and share one, as before."""

    def __init__(
        self, names: Iterable[str], rate: float, burst: int, clock: Callable[[], float]
    ) -> None:
        self.buckets = {name: TokenBucket(rate, burst, clock) for name in names}

    def take(self, name: str) -> float:
        return self.buckets[name].take()
```

Change the import to `from collections.abc import Callable, Iterable`. Replace the docstring's last two sentences ("One bucket per role today ... phase 10.") with: "One bucket per token for each group of routes (ADR 0044): polls, heartbeats, queue reads and progress reads each have their own."

In `app.py`, change the import to `from .ratelimit import PerTokenBuckets, TokenBucket, retry_after`. In `_worker_checker`, change the parameter `bucket: TokenBucket` to `buckets: PerTokenBuckets` and `wait = bucket.take()` to `wait = buckets.take(entry.name)`. Replace lines 398-411 with:

```text
    # One bucket per token in each group (ADR 0044): a /lease hot loop or a leaked token spends only
    # its own allowance. Heartbeats keep a group of their own, so polling as fast as possible can't
    # cost a worker's running jobs their heartbeats.
    names = [e.name for e in entries]
    polls = PerTokenBuckets(names, worker_rate, worker_burst, clock)
    beats = PerTokenBuckets(names, worker_rate, worker_burst, clock)
    worker = [Depends(_worker_checker(worker_registry, polls, metrics.limited))]
    heartbeater = [Depends(_worker_checker(worker_registry, beats, metrics.limited))]
    # KEDA polls every 30 s; 1 a second with a burst of 10 is plenty (Q116).
    reads = PerTokenBuckets(names, 1.0, 10, clock)
    scaler = [Depends(_worker_checker(worker_registry, reads, metrics.limited, role=SCALER))]
    # The progress view: `fleet-progress --watch` asks every 10 s (ADR 0038).
    views = PerTokenBuckets(names, 1.0, 10, clock)
    viewer = [Depends(_worker_checker(worker_registry, views, metrics.limited, role=VIEWER))]
```

- [ ] **Step 4: Run the broker suite**

Run: `(cd broker && FLEET_TEST_DATABASE_URL=postgresql://postgres:plan-throwaway@127.0.0.1:55432/postgres uv run -q pytest -q -p no:cacheprovider)`
Expected: all pass. That includes `test_worker_requests_are_rate_limited`, `test_a_lease_hot_loop_cannot_cost_running_jobs_their_heartbeats`, `test_viewer_requests_are_rate_limited_apart_from_the_scaler` and `test_a_flood_of_queue_reads_is_rate_limited`.

- [ ] **Step 5: Mutation check**

Run: `FLEET_TEST_DATABASE_URL=postgresql://postgres:plan-throwaway@127.0.0.1:55432/postgres uv run --no-project scripts/mutate.py broker/src/fleet_broker/ratelimit.py "{name: TokenBucket(rate, burst, clock) for name in names}" "dict.fromkeys(names, TokenBucket(rate, burst, clock))" --pkg broker -- tests/test_ratelimit.py tests/test_token_registry.py`
Expected: `CAUGHT`.

- [ ] **Step 6: Update docs/security.md (lane A's items)**

Replace lines 67-70 (the "Accepted until phase 10" item) with:

```markdown
- [x] One rate bucket per token (ADR 0044): a buggy worker or a leaked token can use up only its own poll bucket.
      Heartbeats have their own group, so a `/lease` hot loop can't cost running jobs their leases. The ceiling
      per instance is now (worker tokens x 20/s); Cloud Run's max-instances cap still bounds the bill.
```

Replace lines 108-110 (the first two "Before phase 10" items) with:

```markdown
- [x] Per-worker identity: individual hashed tokens and revocation (ADR 0029); every lease and result records its
      token's name (`leased_by`, `done_by`, ADR 0038).
- [x] Lease caps per worker: a registry entry's `max_leases` (ADR 0044); contributor entries get 1, so one bad worker
      holds one job at a time instead of leasing everything.
- [ ] Only count attempts from workers in good standing: deferred with quarantine (below; ADR 0044).
```

- [ ] **Step 7: Commit**

```bash
git add broker/src/fleet_broker/ratelimit.py broker/src/fleet_broker/app.py broker/tests/test_ratelimit.py broker/tests/test_token_registry.py docs/security.md
git commit -q -F - <<'EOF'
feat(broker): one rate bucket per token (ADR 0044)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 4: Worker: the consecutive-failure breaker

**Files:**
- Modify: `worker/src/fleet_worker/exit_policy.py` (whole file shown below)
- Modify: `worker/src/fleet_worker/loop.py:186` (types), `:403-423` (`run`)
- Modify: `worker/src/fleet_worker/cli.py:1-29` (docstring), `:102-121` (parser), `:149-153` (Config), `:235-276` (main)
- Test: `worker/tests/test_exit_policy.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `ExitPolicy(idle_exit=None, stop_claiming_after=None, clock=..., max_consecutive_failures: int | None = None)` with `.failures: int`, `.broken: bool` and `record(outcome)` where outcome is `"ran" | "cached" | "failed" | None`; `loop.Polled`; `cli.EXIT_BROKEN = 3`; `Config.max_consecutive_failures`; the flag `--max-consecutive-failures N` and env `FLEET_MAX_CONSECUTIVE_FAILURES`; the test helper `_stub_main(monkeypatch, fake_run)` in `test_exit_policy.py`.

- [ ] **Step 1: Write the failing tests**

Append to `worker/tests/test_exit_policy.py`:

```python
# --- the breaker: --max-consecutive-failures (ADR 0044) ---


def test_breaker_is_off_by_default():
    policy = ExitPolicy(clock=FakeClock())
    for _ in range(100):
        policy.record("failed")
    assert not policy.should_stop() and not policy.broken


def test_breaker_stops_after_n_failures_in_a_row_and_names_itself():
    policy = ExitPolicy(clock=FakeClock(), max_consecutive_failures=3)
    policy.record("failed")
    policy.record("failed")
    assert not policy.should_stop()
    policy.record("failed")
    assert policy.should_stop() and policy.broken
    assert policy.reason == "max-consecutive-failures 3 reached: 3 jobs in a row failed"


def test_a_finished_job_resets_the_count_and_an_empty_poll_does_not():
    policy = ExitPolicy(clock=FakeClock(), max_consecutive_failures=3)
    for outcome in [
        "failed",
        "failed",
        "ran",
        "failed",
        "failed",
        "cached",
        "failed",
        None,
        "failed",
    ]:
        policy.record(outcome)
        assert not policy.should_stop(), outcome
    policy.record("failed")
    assert policy.should_stop()


@pytest.mark.parametrize("failure", ["job_failed", "invalid_input", "lease_lost"])
def test_the_loop_stops_after_three_failed_jobs_and_never_leases_the_fourth(failure):
    from fleet_worker.loop import InvalidInput, JobFailed, LeaseLost

    def runner(job, keepalive):
        if failure == "job_failed":
            raise JobFailed("bad_output", "x", retryable=True)
        if failure == "invalid_input":
            raise InvalidInput(job.job_id)
        raise LeaseLost(job.job_id)

    leases = [lease_for(n) for n in range(1, 6)]
    worker, broker, clock, policy = make(leases, runner, {"max_consecutive_failures": 3})
    run(worker, policy, clock, [])
    assert [le.job.job_id for le in broker.leases] == ["j4", "j5"]  # never claimed
    assert policy.broken


def _stub_main(monkeypatch, fake_run):
    """main() with the worker loop replaced by fake_run(should_stop, sleep, on_outcome)."""
    from types import SimpleNamespace

    class Ctx:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

    runner = SimpleNamespace(prompt_versions={"echo-v1"}, models={"echo"})
    fake = SimpleNamespace(runner=runner, run=fake_run)
    monkeypatch.setattr(cli.jsonlog, "setup", lambda: None)
    monkeypatch.setattr(cli.Stopper, "install", lambda self: None)
    monkeypatch.setattr(cli, "build", lambda config, metrics: (fake, Ctx()))
    monkeypatch.setattr(cli.telemetry, "setup_metrics", lambda e, i: (object(), lambda: None))
    monkeypatch.setattr(cli.telemetry, "setup", lambda e, i: lambda: None)


def test_main_exits_3_when_the_breaker_trips(monkeypatch):
    def fake_run(should_stop, sleep, on_outcome):
        for _ in range(3):
            on_outcome("failed")
        assert should_stop()

    _stub_main(monkeypatch, fake_run)
    assert cli.main(ENV, ["--max-consecutive-failures", "3"]) == cli.EXIT_BROKEN == 3


def test_cli_reads_the_breaker_from_the_flag_or_the_env():
    assert cli.Config(ENV, ["--max-consecutive-failures", "3"]).max_consecutive_failures == 3
    env = ENV | {"FLEET_MAX_CONSECUTIVE_FAILURES": "5"}
    assert cli.Config(env, []).max_consecutive_failures == 5
    assert cli.Config(env, ["--max-consecutive-failures", "2"]).max_consecutive_failures == 2
    assert cli.Config(ENV, []).max_consecutive_failures is None  # off by default


@pytest.mark.parametrize("bad", ["0", "-1", "x", "1.5", ""])
def test_cli_rejects_a_bad_failure_count(bad):
    with pytest.raises(SystemExit, match="max-consecutive-failures"):
        cli.Config(ENV, ["--max-consecutive-failures", bad])
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `(cd worker && uv run -q pytest tests/test_exit_policy.py -q -p no:cacheprovider)`
Expected: the new tests FAIL. The policy tests fail with `TypeError: ExitPolicy.__init__() got an unexpected keyword argument 'max_consecutive_failures'`. The CLI ones fail with `unrecognized arguments` (an argparse `SystemExit: 2` whose text has no "max-consecutive-failures" match) or `AttributeError`.

- [ ] **Step 3: Implement the policy**

Replace `exit_policy.py`'s docstring and `ExitPolicy` with:

```python
"""When a worker should leave on its own: `--idle-exit` and `--stop-claiming-after` (Q105, ADR 0030), and
`--max-consecutive-failures` (ADR 0044).

All are off by default and generic: a Colab session (a 12 h runtime cap), a Cloud Run Job (a task timeout) and a
contributor's PC end the same way. The clock is injected, so tests move time without sleeping.

The policy is only asked before each new lease (`should_stop`), never in the middle of a job:
a job in hand finishes, its heartbeats continue, and its result is reported before the exit.

The breaker counts leased jobs that did not finish (any failure the loop moves on from: a reported failure, a
bad input, a lost lease, a broker outage after the lease). A finished job resets it; an empty poll changes
nothing. On 2026-12-01 a broken setup cost 3 attempts on each of 89 jobs; with N = 3 each worker stops after 3.
"""
```

(keep `_DURATION`, `_UNITS`, `parse_duration` and `format_duration` as they are; change the typing import to `from typing import Literal`, as before.)

```python
class ExitPolicy:
    def __init__(
        self,
        idle_exit: float | None = None,
        stop_claiming_after: float | None = None,
        clock: Callable[[], float] = lambda: 0.0,
        max_consecutive_failures: int | None = None,
    ) -> None:
        self.idle_exit = idle_exit
        self.stop_claiming_after = stop_claiming_after
        self.max_consecutive_failures = max_consecutive_failures
        self.clock = clock
        self.started = self.last_active = clock()
        self.failures = 0  # leased jobs in a row that did not finish
        self.broken = False  # the breaker tripped: main() exits with EXIT_BROKEN, not 0
        self.reason: str | None = None  # why should_stop said yes, for the exit log line

    def record(self, outcome: Literal["ran", "cached", "failed"] | None) -> None:
        """Called after every poll. A lease (a job run, cached or failed) is activity; an empty poll
        is not. A failed job adds to the breaker's count, a finished one resets it."""
        if outcome is None:
            return
        self.last_active = self.clock()
        self.failures = self.failures + 1 if outcome == "failed" else 0

    def should_stop(self) -> bool:
        limit = self.max_consecutive_failures
        if limit is not None and self.failures >= limit:
            self.broken = True
            self.reason = (
                f"max-consecutive-failures {limit} reached: {self.failures} jobs in a row failed"
            )
            return True
        now = self.clock()
        if self.stop_claiming_after is not None and now - self.started >= self.stop_claiming_after:
            self.reason = f"stop-claiming-after {format_duration(self.stop_claiming_after)} reached"
            return True
        if self.idle_exit is not None and now - self.last_active >= self.idle_exit:
            self.reason = f"idle for {format_duration(self.idle_exit)}"
            return True
        return False
```

- [ ] **Step 4: Report failures from the loop**

In `loop.py`, after `Outcome = Literal["ran", "cached"]`, add:

```python
# What on_outcome sees after each poll (exit_policy): a finished job, a leased job that did not finish
# ("failed", ADR 0044), or None for an empty poll (or a broker outage before any lease).
Polled = Literal["ran", "cached", "failed"] | None
```

In `run`, change the parameter to `on_outcome: Callable[[Polled], None] = lambda outcome: None,`. Change the docstring's last sentence to "on_outcome(outcome) runs after every poll that did not raise: "ran" or "cached" for a finished job, "failed" for a leased job that did not finish, None for an empty poll." Change the closure to:

```text
            def leased() -> None:
                if self.leased:
                    on_outcome("failed")
```

- [ ] **Step 5: Implement the flag, the env and the exit status**

In `cli.py`, after `_HOST = ...`, add:

```python
EXIT_BROKEN = 3  # --max-consecutive-failures tripped: something is wrong here or in the fleet
```

In `_parser()`, before `return p`:

```text
    p.add_argument(
        "--max-consecutive-failures",
        metavar="N",
        help="exit with status 3 after N leased jobs in a row did not finish",
    )
```

After `_duration`, add:

```python
def _count(flag: str, given: str | None, from_env: str | None) -> int | None:
    """A whole number of 1 or more: the flag if given, else its environment variable, else None."""
    text = (given if given is not None else (from_env or "")).strip()
    if given is None and not text:
        return None
    if not (text.isascii() and text.isdigit()) or int(text) < 1:
        raise SystemExit(f"fleet-worker: {flag}: not a whole number of 1 or more: {text!r}")
    return int(text)
```

In `Config.__init__`, after `self.stop_claiming_after = ...`:

```text
        self.max_consecutive_failures = _count(
            "--max-consecutive-failures",
            args.max_consecutive_failures,
            env.get("FLEET_MAX_CONSECUTIVE_FAILURES"),
        )
```

In `main`, build the policy as `policy = ExitPolicy(config.idle_exit, config.stop_claiming_after, time.monotonic, config.max_consecutive_failures)` and replace the final `return 0` with `return EXIT_BROKEN if policy.broken else 0`. In the module docstring, after the `FLEET_STOP_CLAIMING_AFTER` entry, add:

```
  FLEET_MAX_CONSECUTIVE_FAILURES
                      same as --max-consecutive-failures N: take no new lease after N leased jobs in a
                      row did not finish, and exit with status 3 (ADR 0044)
```

and change "Both are off by default" to "All three are off by default".

- [ ] **Step 6: Run the worker suite**

Run: `(cd worker && uv run -q pytest -q -p no:cacheprovider)`
Expected: all pass. That includes the existing `test_a_long_job_that_fails_does_not_make_the_worker_idle`, because `"failed"` still counts as activity.

- [ ] **Step 7: Mutation checks** (each `CAUGHT`)

```bash
uv run --no-project scripts/mutate.py worker/src/fleet_worker/exit_policy.py "self.failures >= limit" "self.failures > limit" --pkg worker -- tests/test_exit_policy.py
uv run --no-project scripts/mutate.py worker/src/fleet_worker/exit_policy.py 'if outcome == "failed" else 0' 'if outcome != "ran" else 0' --pkg worker -- tests/test_exit_policy.py
uv run --no-project scripts/mutate.py worker/src/fleet_worker/loop.py 'on_outcome("failed")' 'on_outcome("ran")' --pkg worker -- tests/test_exit_policy.py
```

- [ ] **Step 8: Commit**

```bash
git add worker/src/fleet_worker/exit_policy.py worker/src/fleet_worker/loop.py worker/src/fleet_worker/cli.py worker/tests/test_exit_policy.py
git commit -q -F - <<'EOF'
feat(worker): --max-consecutive-failures stops a worker that keeps failing (ADR 0044)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 5: Worker: Windows stop signals

**Files:**
- Modify: `worker/src/fleet_worker/cli.py:167-191` (`Stopper`)
- Test: `worker/tests/test_cli.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `Stopper(exit_now: Callable[[int], object] = os._exit)`; `cli.EXIT_INTERRUPTED = 130`. The log message `"received signal %s: stopping after the current job"` keeps its text; `start.ps1` matches it in Task 10.

- [ ] **Step 1: Write the failing tests**

Append to `worker/tests/test_cli.py` (add `import signal` and `from fleet_worker import cli` to its imports if missing):

```python
# --- Windows stop signals (ADR 0044) ---


def test_a_second_ctrl_c_exits_at_once():
    exits = []
    stopper = Stopper(exit_now=exits.append)
    stopper.handle(signal.SIGINT)
    assert stopper.should_stop() and exits == []  # the first finishes the job in hand
    stopper.handle(signal.SIGINT)
    assert exits == [cli.EXIT_INTERRUPTED] == [130]


def test_sigterm_twice_still_finishes_the_job():
    # docker stop, Cloud Run and Kubernetes send SIGTERM, then SIGKILL: no change for them.
    exits = []
    stopper = Stopper(exit_now=exits.append)
    stopper.handle(signal.SIGTERM)
    stopper.handle(signal.SIGTERM)
    assert exits == [] and stopper.should_stop()


def test_sigbreak_exits_at_once(monkeypatch):
    monkeypatch.setattr(signal, "SIGBREAK", 21, raising=False)  # Windows' value
    exits = []
    Stopper(exit_now=exits.append).handle(21)
    assert exits == [cli.EXIT_INTERRUPTED]


def test_install_adds_sigbreak_only_where_it_exists(monkeypatch):
    seen = []
    monkeypatch.setattr(signal, "signal", lambda sig, handler: seen.append(sig))
    monkeypatch.delattr(signal, "SIGBREAK", raising=False)
    Stopper().install()
    assert seen == [signal.SIGTERM, signal.SIGINT]
    seen.clear()
    monkeypatch.setattr(signal, "SIGBREAK", 21, raising=False)
    Stopper().install()
    assert seen == [signal.SIGTERM, signal.SIGINT, 21]
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `(cd worker && uv run -q pytest tests/test_cli.py -q -p no:cacheprovider -k "ctrl_c or sigterm_twice or sigbreak")`
Expected: FAIL with `TypeError: Stopper.__init__() got an unexpected keyword argument 'exit_now'` and `assert [15, 2] == [15, 2, 21]`.

- [ ] **Step 3: Implement**

In `cli.py`, after `EXIT_BROKEN`, add `EXIT_INTERRUPTED = 130  # a second Ctrl+C, or the console window closed (128 + SIGINT)`. Replace `Stopper` up to `should_stop` with:

```python
class Stopper:
    """Turns SIGTERM / SIGINT into a clean stop, and on a console a second Ctrl+C into an exit now.

    docker stop, Cloud Run scale-in and Kubernetes evictions send SIGTERM, then SIGKILL
    after a grace period (10 s in Docker). The worker finishes the job in hand, takes no
    new lease, and exits. Backoff sleeps wait on an Event, so a stop wakes them at once
    instead of after up to 60 s. A SIGKILL mid-job is still safe: the lease just expires.

    On a console (the contributor installer, ADR 0044) a second Ctrl+C exits at once, and so
    does SIGBREAK on Windows: Ctrl+Break, or the console window closing (Windows then ends the
    process within seconds anyway). The unfinished job returns when its lease expires. Python
    runs the handler when the main thread next runs Python code, so on Windows "at once" can
    wait for the model request in flight.
    """

    def __init__(self, exit_now: Callable[[int], object] = os._exit) -> None:
        self.event = threading.Event()
        self.exit_now = exit_now  # os._exit: no cleanup, the point is to stop now

    def install(self) -> None:
        signals = [signal.SIGTERM, signal.SIGINT]
        if hasattr(signal, "SIGBREAK"):  # Windows only
            signals.append(signal.SIGBREAK)
        for sig in signals:
            signal.signal(sig, self.handle)

    def handle(self, signum: int, frame: object = None) -> None:
        again = signum == signal.SIGINT and self.event.is_set()
        if again or signum == getattr(signal, "SIGBREAK", None):
            log.warning(
                "received signal %s: exiting now; the job in hand returns when its lease expires",
                signum,
            )
            self.exit_now(EXIT_INTERRUPTED)
            return
        log.info("received signal %s: stopping after the current job", signum)
        self.event.set()
```

- [ ] **Step 4: Run the worker suite**

Run: `(cd worker && uv run -q pytest -q -p no:cacheprovider)`
Expected: all pass. That includes `test_sigterm_wakes_an_idle_worker_immediately`.

- [ ] **Step 5: Mutation check**

Run: `uv run --no-project scripts/mutate.py worker/src/fleet_worker/cli.py "again = signum == signal.SIGINT and self.event.is_set()" "again = False" --pkg worker -- tests/test_cli.py`
Expected: `CAUGHT`.

- [ ] **Step 6: Commit**

```bash
git add worker/src/fleet_worker/cli.py worker/tests/test_cli.py
git commit -q -F - <<'EOF'
feat(worker): a second Ctrl+C or SIGBREAK exits at once (ADR 0044)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 6: Worker: the launcher's contract and version 0.0.6

The spec needs two things the worker does not do today. First, `start.ps1` must say "this invite is no longer valid" on a 401: today a 401 escapes `main()` as an `httpx.HTTPStatusError` traceback with exit status 1 (`http_broker.py:88`, `cli.py:265-276`). Second, it must print "shot done in 9.8 s", but no log line marks when a job was leased (`loop.py:328-336`).

**Files:**
- Modify: `worker/src/fleet_worker/loop.py:335` (after `self.leased = True`)
- Modify: `worker/src/fleet_worker/cli.py` (`main`, docstring)
- Modify: `worker/pyproject.toml:3`, `worker/uv.lock` (regenerated)
- Test: `worker/tests/test_loop.py`, `worker/tests/test_exit_policy.py`

**Interfaces:**
- Consumes: `_stub_main` (Task 4).
- Produces: the INFO log line `"job leased"` with extras `job_id`, `model` and `prompt_version`, logged before `"job completed"`. `cli.EXIT_TOKEN_REFUSED = 4`. Worker version `0.0.6`.

- [ ] **Step 1: Write the failing tests**

Append to `worker/tests/test_loop.py` (add `import logging` to its imports):

```python
def test_each_lease_is_logged_before_its_completion(caplog):
    # ADR 0044: a console (the contributor's start.ps1) times each job from this line.
    clock, store = FakeClock(), FakeStore()
    broker = FakeBroker([Lease(Job("j1", "1" * 64, "m", "v1"), "t", 60, 1000.0)], store, clock)
    worker = Worker(broker, store, declares(lambda job, keepalive: b"ok", "v1"), clock)
    with caplog.at_level(logging.INFO, logger="fleet_worker"):
        assert worker.run_once() == "ran"
    lines = [(r.getMessage(), getattr(r, "job_id", None)) for r in caplog.records]
    assert lines.index(("job leased", "j1")) < lines.index(("job completed", "j1"))
```

Append to `worker/tests/test_exit_policy.py` (add `import httpx` at the top):

```python
def _http_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://127.0.0.1:8000/lease")
    return httpx.HTTPStatusError(
        str(status), request=request, response=httpx.Response(status, request=request)
    )


def test_a_401_exits_with_its_own_status(monkeypatch, caplog):
    def fake_run(should_stop, sleep, on_outcome):
        raise _http_error(401)

    _stub_main(monkeypatch, fake_run)
    with caplog.at_level(logging.ERROR, logger="fleet_worker"):
        assert cli.main(ENV) == cli.EXIT_TOKEN_REFUSED == 4
    assert any("HTTP 401" in r.getMessage() for r in caplog.records)


def test_other_http_errors_still_propagate(monkeypatch):
    def fake_run(should_stop, sleep, on_outcome):
        raise _http_error(403)

    _stub_main(monkeypatch, fake_run)
    with pytest.raises(httpx.HTTPStatusError):
        cli.main(ENV)
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `(cd worker && uv run -q pytest tests/test_loop.py tests/test_exit_policy.py -q -p no:cacheprovider -k "logged_before or 401 or other_http")`
Expected: FAIL with `ValueError: ('job leased', 'j1') is not in list` and `httpx.HTTPStatusError: 401`.

- [ ] **Step 3: Implement**

In `loop.py`'s `run_once`, right after `job = self.lease.job`:

```text
        # One line per lease, so a console can time each job (start.ps1, ADR 0044). Labels only.
        log.info(
            "job leased",
            extra={"job_id": job.job_id, "model": job.model, "prompt_version": job.prompt_version},
        )
```

In `cli.py`, after `EXIT_INTERRUPTED`, add `EXIT_TOKEN_REFUSED = 4  # the broker answered 401: the token was revoked or is wrong`. In `main`, replace the `try:` / `finally:` block with:

```text
    try:
        with client:
            worker.run(
                should_stop=lambda: stopper.should_stop() or policy.should_stop(),
                sleep=stopper.sleep,
                on_outcome=policy.record,
            )
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 401:
            raise
        # Still no retry (ADR 0007: a 401 stops the worker), but a plain line and an exit status of
        # its own, so a launcher can say "this invite is no longer valid" (ADR 0044).
        log.error("the broker refused this worker's token (HTTP 401): revoked or wrong; exiting")
        return EXIT_TOKEN_REFUSED
    finally:
        flush_traces()  # the last job's spans, before the process exits
        flush_metrics()  # and the last metrics window
```

Add to the module docstring, at its end, before the closing `"""`:

```
Exit status: 0 for a stop (a signal, --idle-exit, --stop-claiming-after), 3 when --max-consecutive-failures
tripped, 4 when the broker refused the token (401), 130 for a second Ctrl+C or a closed console (ADR 0044),
1 for anything else.
```

- [ ] **Step 4: Bump the version and relock**

Change `worker/pyproject.toml` line 3 to `version = "0.0.6"`. Run `(cd worker && uv lock)`, then `git diff --stat worker/uv.lock`.
Expected: `worker/uv.lock | 2 +-` (only the `fleet-worker` version line).

- [ ] **Step 5: Run the worker suite and the notebook lock check**

Run: `(cd worker && uv run -q pytest -q -p no:cacheprovider) && uv run -q --no-project --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_notebook.py`
Expected: all pass. `requirements-colab.txt` is unchanged because the export has `--no-emit-project`.

- [ ] **Step 6: Mutation check**

Run: `uv run --no-project scripts/mutate.py worker/src/fleet_worker/cli.py "if e.response.status_code != 401:" "if e.response.status_code != 999:" --pkg worker -- tests/test_exit_policy.py`
Expected: `CAUGHT`.

- [ ] **Step 7: Commit**

```bash
git add worker/src/fleet_worker/loop.py worker/src/fleet_worker/cli.py worker/pyproject.toml worker/uv.lock worker/tests/test_loop.py worker/tests/test_exit_policy.py
git commit -q -F - <<'EOF'
feat(worker): 0.0.6, a job leased line and exit status 4 on a refused token (ADR 0044)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 7: `scripts/new-invite.ps1`

**Files:**
- Create: `scripts/new-invite.ps1`
- Modify: `scripts/new-worker-token.ps1:30` (case-sensitive name check). Its `ValidatePattern` ignores case, so `-Name PC` makes an entry that `registry.py:77` refuses, and a registry roll with that entry stops the broker.
- Modify: `.gitignore` (add `*.fleetinvite`)
- Create: `scripts/tests/test_new_invite.py`; Modify: `scripts/tests/test_new_worker_token.py`

**Interfaces:**
- Consumes: `new-worker-token.ps1 -Name <n> -Clearance open` (prints one JSON line; stores `FLEET_WORKER_TOKEN_<NAME>` in the `fleet` vault); `Get-Secret -Vault fleet -Name <n> -AsPlainText`; `registry.parse_registry` with `max_leases` (Task 1).
- Produces: `./scripts/new-invite.ps1 -Name <n> -BrokerUrl https://<host> -OutFile <path>.fleetinvite`, which writes the invite JSON (UTF-8, no BOM, one line) and prints the entry `{"name","sha256","clearance":["open"],"max_leases":1}`; the test helper `test_new_invite.run(tmp_path, arguments) -> (proc, vault_path)`.

- [ ] **Step 1: Write the failing tests**

Create `scripts/tests/test_new_invite.py`:

```python
"""scripts/new-invite.ps1 (ADR 0044): an open-only token capped at one lease, written into an invite
file for the contributor installer; only the registry entry is printed."""

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "new-invite.ps1"
PWSH = shutil.which("pwsh") or shutil.which("powershell")
BROKER = "https://fleet-broker-abc123-uc.a.run.app"  # a made-up URL of the right shape

pytestmark = pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")

STAND_INS = """
function Get-SecretInfo { param($Vault, $Name) if (Test-Path $env:FLEET_TEST_VAULT) { Get-Content $env:FLEET_TEST_VAULT | Where-Object { $_ -like "$Name=*" } } }
function Set-Secret { param($Vault, $Name, $Secret) Add-Content -Path $env:FLEET_TEST_VAULT -Value "$Name=$Secret" }
function Get-Secret { param($Vault, $Name, [switch]$AsPlainText) (Get-Content $env:FLEET_TEST_VAULT | Where-Object { $_ -like "$Name=*" }) -replace '^[^=]*=', '' }
"""


def run(tmp_path, arguments: str):
    vault = tmp_path / "vault.txt"
    stand_ins = tmp_path / "stand-ins.ps1"
    stand_ins.write_text(STAND_INS, encoding="utf-8")
    env = {**os.environ, "FLEET_TEST_VAULT": str(vault)}
    proc = subprocess.run(
        [
            PWSH,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f". '{stand_ins}'; & '{SCRIPT}' {arguments}",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=tmp_path,
    )
    return proc, vault


def registry():
    spec = importlib.util.spec_from_file_location(
        "registry", ROOT / "broker" / "src" / "fleet_broker" / "registry.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_writes_the_invite_and_prints_a_capped_open_entry(tmp_path):
    proc, vault = run(tmp_path, f"-Name alex -BrokerUrl {BROKER} -OutFile ./alex.fleetinvite")
    assert proc.returncode == 0, proc.stderr
    _, _, token = vault.read_text(encoding="utf-8").strip().partition("=")
    raw = (tmp_path / "alex.fleetinvite").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")  # no BOM
    assert json.loads(raw) == {"v": 1, "broker_url": BROKER, "name": "alex", "token": token}
    entry = json.loads(proc.stdout)
    assert entry == {
        "name": "alex",
        "sha256": hashlib.sha256(token.encode()).hexdigest(),
        "clearance": ["open"],
        "max_leases": 1,
    }
    assert token not in proc.stdout and token not in proc.stderr
    (parsed,) = registry().parse_registry(
        json.dumps({"tokens": [entry]}), {"footage", "derived", "open"}
    )
    assert parsed.max_leases == 1 and parsed.clearance == {"open"}


@pytest.mark.parametrize(
    "arguments",
    [
        "-Name alex -BrokerUrl http://fleet.example -OutFile ./a.fleetinvite",
        f"-Name alex -BrokerUrl {BROKER}/ -OutFile ./a.fleetinvite",
        "-Name alex -BrokerUrl https://Fleet.example -OutFile ./a.fleetinvite",
        f"-Name alex -BrokerUrl {BROKER}/x -OutFile ./a.fleetinvite",
        f"-Name alex -BrokerUrl {BROKER}:8443 -OutFile ./a.fleetinvite",
        f"-Name Alex -BrokerUrl {BROKER} -OutFile ./a.fleetinvite",
        f"-Name alex -BrokerUrl {BROKER} -OutFile ./a.json",
    ],
)
def test_refuses_bad_input_before_making_a_token(tmp_path, arguments):
    proc, vault = run(tmp_path, arguments)
    assert proc.returncode != 0
    assert not vault.exists()  # nothing stored, no orphan token


def test_refuses_to_overwrite_an_invite(tmp_path):
    (tmp_path / "a.fleetinvite").write_text("x", encoding="utf-8")
    proc, vault = run(tmp_path, f"-Name alex -BrokerUrl {BROKER} -OutFile ./a.fleetinvite")
    assert proc.returncode != 0 and not vault.exists()


def test_invites_are_git_ignored():
    proc = subprocess.run(["git", "check-ignore", "-q", "x.fleetinvite"], cwd=ROOT, check=False)
    assert proc.returncode == 0
```

Append to `scripts/tests/test_new_worker_token.py`:

```python
def test_an_upper_case_name_is_refused(tmp_path):
    # ValidatePattern ignores case: "PC" passed it and made an entry the broker refuses at startup.
    proc, vault = run(tmp_path, "-Name PC -Clearance open")
    assert proc.returncode != 0 and not vault.exists()
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run -q --no-project --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_new_invite.py scripts/tests/test_new_worker_token.py`
Expected: the new-invite tests FAIL (the script does not exist: non-zero exit, `FileNotFoundError` on the invite). `test_invites_are_git_ignored` FAILS. `test_an_upper_case_name_is_refused` FAILS with `assert 0 != 0`.

- [ ] **Step 3: Fix new-worker-token.ps1**

After `$ErrorActionPreference = 'Stop'` in `scripts/new-worker-token.ps1`, add:

```powershell
# ValidatePattern ignores case, and $ also matches before a trailing newline: check again exactly, as the broker does.
if ($Name -cnotmatch '^[a-z0-9-]{1,32}\z') { throw "-Name must be 1-32 lower-case letters, digits or '-' (the broker's registry rule)" }
```

- [ ] **Step 4: Write new-invite.ps1**

Create `scripts/new-invite.ps1`:

```powershell
<#
Makes a contributor invite (ADR 0044; docs/runbook.md "Adding a contributor"): an `open`-only worker token, capped
at one lease, written into <name>.fleetinvite for the contributor installer.

  ./scripts/new-invite.ps1 -Name alex -BrokerUrl https://<broker host> -OutFile ./alex.fleetinvite

It runs new-worker-token.ps1 -Clearance open (the token goes into the `fleet` vault as FLEET_WORKER_TOKEN_<NAME>),
reads the token back from the vault, writes {"v": 1, "broker_url", "name", "token"} to -OutFile, and prints ONLY
the registry entry, with "max_leases": 1. The invite holds the token in plain text: send it privately, never in a
shared channel, then delete your copy. The entry goes live with the next registry roll.
-BrokerUrl must be exactly the URL built into the installer (scripts/build-installer.ps1): https://<host> in lower
case, no port, path or trailing slash. The installer refuses an invite whose URL differs by one character.
#>
param(
  [Parameter(Mandatory)][string]$Name,
  [Parameter(Mandatory)][string]$BrokerUrl,
  [Parameter(Mandatory)][string]$OutFile
)
$ErrorActionPreference = 'Stop'

# Every check first: a refused call must leave no token in the vault.
if ($Name -cnotmatch '^[a-z0-9-]{1,32}\z') { throw "-Name must be 1-32 lower-case letters, digits or '-'" }
if ($BrokerUrl -cnotmatch '^https://[a-z0-9]([a-z0-9.-]*[a-z0-9])?\z') {
  throw '-BrokerUrl must be https://<host> in lower case, with no port, path or trailing slash'
}
if ([IO.Path]::GetExtension($OutFile) -cne '.fleetinvite') { throw '-OutFile must end in .fleetinvite' }
$full = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutFile)
if (Test-Path -LiteralPath $full) { throw "$OutFile already exists; delete it or choose another name" }

$entryLine = & (Join-Path $PSScriptRoot 'new-worker-token.ps1') -Name $Name -Clearance open
$secretName = 'FLEET_WORKER_TOKEN_' + $Name.ToUpperInvariant().Replace('-', '_')
$token = Get-Secret -Vault fleet -Name $secretName -AsPlainText
try {
  $invite = [ordered]@{ v = 1; broker_url = $BrokerUrl; name = $Name; token = $token } | ConvertTo-Json -Compress
  [IO.File]::WriteAllText($full, $invite, (New-Object System.Text.UTF8Encoding $false))
} finally {
  $token = $null
  $invite = $null
}

$entry = $entryLine | ConvertFrom-Json
[ordered]@{ name = $entry.name; sha256 = $entry.sha256; clearance = @($entry.clearance); max_leases = 1 } | ConvertTo-Json -Compress
[Console]::Error.WriteLine("Wrote $OutFile. Send it privately, then delete your copy: it holds the token. Add the line above to the registry and roll (docs/runbook.md, 'Adding a contributor'). The contributor's first run downloads about 8 GB.")
```

Add to `.gitignore`, under its secrets section, or at the end if there is none:

```
# Contributor invites hold a worker token in plain text (scripts/new-invite.ps1)
*.fleetinvite
```

- [ ] **Step 5: Run the tests and confirm they pass**

Run: `uv run -q --no-project --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_new_invite.py scripts/tests/test_new_worker_token.py`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add scripts/new-invite.ps1 scripts/new-worker-token.ps1 .gitignore scripts/tests/test_new_invite.py scripts/tests/test_new_worker_token.py
git commit -q -F - <<'EOF'
feat(scripts): new-invite.ps1 makes a capped open-only contributor invite (ADR 0044)

new-worker-token.ps1 now refuses an upper-case name, which ValidatePattern let through.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 8: Installer module: install-time checks

**Files:**
- Create: `installer/windows/FleetInstaller.psm1`
- Create: `scripts/tests/pwsh.py`, `scripts/tests/test_installer_checks.py`

**Interfaces:**
- Consumes: `test_new_invite.run` (Task 7) for one cross-check.
- Produces (PowerShell, exported by `Export-ModuleMember -Function *-*`):
  - `Test-BrokerUrl -Url <object> -> bool`
  - `Test-Invite -Text <string> -BrokerUrl <string> -> [pscustomobject]{Ok:bool; Message:string; Name:string|null; Token:string|null}`
  - `Get-GpuVendor -Name <string> -Compatibility <string> -> 'nvidia'|'amd'|$null`
  - `Get-GpuVerdict -Adapters <object[]> -> {Ok; Message; Vendor; Name; VramBytes}` (adapters have `Name`, `AdapterCompatibility`, `VramBytes`)
  - `ConvertTo-ByteCount -Value <object> -> long`
  - `Test-FreeDisk -FreeBytes <long> -NeededBytes <long> -> {Ok; Message}`
  - `Test-FileHash -Path <string> -Sha256 <64 lower hex> -> bool` (.NET SHA-256, no `Get-FileHash`)
  - `Save-PinnedFile -Url <string> -Sha256 <string> -Path <string> [-Download <scriptblock(url, outFile)>]`
- Produces (Python, `scripts/tests/pwsh.py`): `SHELLS: list[str]`, `MODULE: Path`, `WIN: Path`, `ps(shell: str, script: str, **env: str) -> object` (runs `script` with the module imported and parses stdout as JSON; `None` for empty output), `run_ps(shell, script, **env) -> CompletedProcess`, `shell_id(path) -> str`.

- [ ] **Step 1: Write the test harness**

Create `scripts/tests/pwsh.py`:

```python
"""Runs PowerShell from pytest for the contributor installer's tests (ADR 0044).

Every shell found is used: pwsh 7 (CI's Ubuntu runners, the maintainer's PC) and Windows PowerShell 5.1
(what a contributor's Windows has; found only on Windows). 5.1 is started without the parent's
PSModulePath: inheriting pwsh 7's module folders breaks 5.1's own cmdlets (Get-FileHash and
Import-PowerShellDataFile go missing; seen on the maintainer's PC, 2026-12-01)."""

import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WIN = ROOT / "installer" / "windows"
MODULE = WIN / "FleetInstaller.psm1"
SHELLS = [s for s in (shutil.which("pwsh"), shutil.which("powershell")) if s]
PREAMBLE = (
    "$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'; "
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    f"Import-Module '{MODULE}' -Force; "
)


def shell_id(path: str) -> str:
    return Path(path).stem.lower()


def run_ps(shell: str, script: str, **env: str) -> subprocess.CompletedProcess:
    environment = {**os.environ, **env}
    if shell_id(shell) == "powershell":
        environment.pop("PSModulePath", None)
    return subprocess.run(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            PREAMBLE + script,
        ],
        capture_output=True,
        encoding="utf-8",
        check=False,
        env=environment,
    )


def ps(shell: str, script: str, **env: str) -> object:
    proc = run_ps(shell, script, **env)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout) if proc.stdout.strip() else None
```

- [ ] **Step 2: Write the failing tests**

Create `scripts/tests/test_installer_checks.py`:

```python
"""The installer's checks before anything is downloaded (ADR 0044, spec sections 1-2): the invite, the GPU, the
disk, and hash-pinned downloads. Plus the folder's rules: ASCII, Windows PowerShell 5.1 syntax."""

import hashlib
import json
import os
import re

import pytest
from pwsh import SHELLS, WIN, ps, run_ps, shell_id

pytestmark = pytest.mark.skipif(
    not SHELLS, reason="PowerShell (pwsh or powershell) is not installed"
)
BROKER = "https://fleet-broker-abc123-uc.a.run.app"
TOKEN = "A" * 21 + "-" + "b" * 20 + "_"  # 43 URL-safe characters, a test value
GOOD = {"v": 1, "broker_url": BROKER, "name": "alex", "token": TOKEN}


@pytest.fixture(scope="module", params=SHELLS, ids=shell_id)
def shell(request):
    return request.param


def invite(**changes) -> str:
    return json.dumps({**GOOD, **changes})


INVITES = {
    "good": (json.dumps(GOOD), True),
    "good with a BOM-less trailing newline": (json.dumps(GOOD) + "\n", True),
    "v 2": (invite(v=2), False),
    "v string": (invite(v="1"), False),
    "v float": (invite(v=1.0), False),
    "v true": (invite(v=True), False),
    "other host": (invite(broker_url="https://evil.example"), False),
    "trailing slash": (invite(broker_url=BROKER + "/"), False),
    "upper-case url": (invite(broker_url=BROKER.upper()), False),
    "http": (invite(broker_url=BROKER.replace("https", "http")), False),
    "upper-case name": (invite(name="Alex"), False),
    "underscore name": (invite(name="a_b"), False),
    "empty name": (invite(name=""), False),
    "long name": (invite(name="a" * 33), False),
    "name with newline": (invite(name="alex\n"), False),
    "short token": (invite(token=TOKEN[:-1]), False),
    "long token": (invite(token=TOKEN + "x"), False),
    "token with plus": (invite(token="+" + TOKEN[1:]), False),
    "token with newline": (invite(token=TOKEN[:-1] + "\n"), False),
    "extra key": (json.dumps({**GOOD, "note": "x"}), False),
    "missing key": (json.dumps({k: v for k, v in GOOD.items() if k != "token"}), False),
    "upper-case key": (json.dumps({**{k: v for k, v in GOOD.items() if k != "v"}, "V": 1}), False),
    "not json": ("{", False),
    "array": ("[1]", False),
    "empty": ("", False),
    "too large": (json.dumps({**GOOD, "pad": "x" * 5000}), False),
}


@pytest.fixture(scope="module")
def invite_verdicts(shell, tmp_path_factory):
    cases = tmp_path_factory.mktemp("invites") / "cases.json"
    cases.write_text(json.dumps({k: v[0] for k, v in INVITES.items()}), encoding="utf-8")
    script = (
        "$cases = [IO.File]::ReadAllText($env:CASES) | ConvertFrom-Json; $out = [ordered]@{}; "
        "foreach ($p in $cases.PSObject.Properties) { $out[$p.Name] = Test-Invite -Text $p.Value -BrokerUrl $env:URL }; "
        "$out | ConvertTo-Json -Depth 3 -Compress"
    )
    return ps(shell, script, CASES=str(cases), URL=BROKER)


@pytest.mark.parametrize("case", INVITES, ids=list(INVITES))
def test_invite_checks(invite_verdicts, case):
    verdict, ok = invite_verdicts[case], INVITES[case][1]
    assert verdict["Ok"] is ok, verdict["Message"]
    if ok:
        assert (verdict["Name"], verdict["Token"]) == ("alex", TOKEN)
    else:
        assert verdict["Token"] is None and verdict["Name"] is None and verdict["Message"]


def test_an_invite_from_new_invite_passes(shell, tmp_path):
    from test_new_invite import run

    proc, _ = run(tmp_path, f"-Name alex -BrokerUrl {BROKER} -OutFile ./alex.fleetinvite")
    assert proc.returncode == 0, proc.stderr
    got = ps(
        shell,
        "Test-Invite -Text ([IO.File]::ReadAllText($env:INVITE)) -BrokerUrl $env:URL | ConvertTo-Json -Compress",
        INVITE=str(tmp_path / "alex.fleetinvite"),
        URL=BROKER,
    )
    assert got["Ok"] and got["Name"] == "alex"


GB = 1024**3
GPUS = {
    "nvidia beside an intel igpu": (
        [
            {
                "Name": "Intel(R) UHD Graphics 770",
                "AdapterCompatibility": "Intel Corporation",
                "VramBytes": 1 * GB,
            },
            {
                "Name": "NVIDIA GeForce RTX 3060",
                "AdapterCompatibility": "NVIDIA",
                "VramBytes": 12 * GB,
            },
        ],
        "nvidia",
    ),
    "amd": (
        [
            {
                "Name": "AMD Radeon RX 9070",
                "AdapterCompatibility": "Advanced Micro Devices, Inc.",
                "VramBytes": 16 * GB,
            }
        ],
        "amd",
    ),
    "exactly 8 GB": (
        [
            {
                "Name": "NVIDIA GeForce RTX 4060",
                "AdapterCompatibility": "NVIDIA",
                "VramBytes": 8 * GB,
            }
        ],
        "nvidia",
    ),
    "4 GB": (
        [
            {
                "Name": "NVIDIA GeForce GTX 1650",
                "AdapterCompatibility": "NVIDIA",
                "VramBytes": 4 * GB,
            }
        ],
        None,
    ),
    "intel only": (
        [
            {
                "Name": "Intel(R) Arc(TM) A770",
                "AdapterCompatibility": "Intel Corporation",
                "VramBytes": 16 * GB,
            }
        ],
        None,
    ),
    "basic display": (
        [
            {
                "Name": "Microsoft Basic Display Adapter",
                "AdapterCompatibility": "(Standard display types)",
                "VramBytes": 0,
            }
        ],
        None,
    ),
    "none": ([], None),
}


@pytest.fixture(scope="module")
def gpu_verdicts(shell, tmp_path_factory):
    cases = tmp_path_factory.mktemp("gpus") / "cases.json"
    cases.write_text(json.dumps({k: v[0] for k, v in GPUS.items()}), encoding="utf-8")
    script = (
        "$cases = [IO.File]::ReadAllText($env:CASES) | ConvertFrom-Json; $out = [ordered]@{}; "
        "foreach ($p in $cases.PSObject.Properties) { $out[$p.Name] = Get-GpuVerdict -Adapters @($p.Value | Where-Object { $_ }) }; "
        "$out | ConvertTo-Json -Depth 3 -Compress"
    )
    return ps(shell, script, CASES=str(cases))


@pytest.mark.parametrize("case", GPUS, ids=list(GPUS))
def test_gpu_verdict(gpu_verdicts, case):
    verdict, vendor = gpu_verdicts[case], GPUS[case][1]
    assert verdict["Ok"] is (vendor is not None), verdict["Message"]
    if vendor:
        assert verdict["Vendor"] == vendor
    else:
        assert "Nothing was downloaded" in verdict["Message"]
    if case == "4 GB":
        assert "4 GB" in verdict["Message"] and "8 GB" in verdict["Message"]


def test_byte_counts_from_the_registry(shell):
    got = ps(
        shell,
        "@((ConvertTo-ByteCount ([long]17179869184)), (ConvertTo-ByteCount -Value ([byte[]](0,0,0,0,4,0,0,0))), "
        "(ConvertTo-ByteCount -Value ([byte[]](0,0,0,0x80))), (ConvertTo-ByteCount $null)) | ConvertTo-Json -Compress",
    )
    assert got == [16 * GB, 16 * GB, 2 * GB, 0]


def test_free_disk(shell):
    got = ps(
        shell,
        "@((Test-FreeDisk -FreeBytes 12GB -NeededBytes 12GB).Ok, (Test-FreeDisk -FreeBytes 11GB -NeededBytes 12GB).Ok) | ConvertTo-Json -Compress",
    )
    assert got == [True, False]


def test_file_hash(shell, tmp_path):
    f = tmp_path / "f.bin"
    f.write_bytes(b"hello")
    good = hashlib.sha256(b"hello").hexdigest()
    got = ps(
        shell,
        "@((Test-FileHash -Path $env:F -Sha256 $env:H), (Test-FileHash -Path $env:F -Sha256 ('0' * 64)), "
        "(Test-FileHash -Path ($env:F + '.missing') -Sha256 $env:H)) | ConvertTo-Json -Compress",
        F=str(f),
        H=good,
    )
    assert got == [True, False, False]
    upper = run_ps(shell, "Test-FileHash -Path $env:F -Sha256 $env:H.ToUpper()", F=str(f), H=good)
    assert upper.returncode != 0  # a malformed pin is a bug in pins.json: loud, not "mismatch"


def test_save_pinned_file_keeps_only_bytes_with_the_pinned_hash(shell, tmp_path):
    good = hashlib.sha256(b"hello").hexdigest()
    target = tmp_path / "x.zip"
    ok = run_ps(
        shell,
        "Save-PinnedFile -Url 'https://example.invalid/x' -Sha256 $env:H -Path $env:P -Download { param($u, $o) [IO.File]::WriteAllText($o, 'hello') }",
        H=good,
        P=str(target),
    )
    assert ok.returncode == 0, ok.stderr
    assert target.read_bytes() == b"hello" and not (tmp_path / "x.zip.part").exists()
    # present and right: no download at all
    again = run_ps(
        shell,
        "Save-PinnedFile -Url 'https://example.invalid/x' -Sha256 $env:H -Path $env:P -Download { throw 'downloaded again' }",
        H=good,
        P=str(target),
    )
    assert again.returncode == 0, again.stderr
    evil = tmp_path / "y.zip"
    bad = run_ps(
        shell,
        "Save-PinnedFile -Url 'https://example.invalid/y' -Sha256 $env:H -Path $env:P -Download { param($u, $o) [IO.File]::WriteAllText($o, 'evil') }",
        H=good,
        P=str(evil),
    )
    assert bad.returncode != 0 and "does not match" in bad.stderr
    assert not evil.exists() and not (tmp_path / "y.zip.part").exists()


# --- rules for every file in installer/windows (Review Focus 2) ---

INSTALLER_FILES = sorted(p for p in WIN.iterdir() if p.suffix in {".ps1", ".psm1", ".cmd", ".json"})
FORBIDDEN = {
    r"\?\?": "?? (pwsh 7 only)",
    r"\?\.": "?. (pwsh 7 only)",
    r"&&|\|\|": "&& or || (pwsh 7 only)",
    r"-AsHashtable": "ConvertFrom-Json -AsHashtable (pwsh 7 only)",
    r"ConvertFrom-Json[^\r\n]*-Depth": "ConvertFrom-Json -Depth (pwsh 7 only)",
    r"ConvertFrom-SecureString[^\r\n]*-AsPlainText": "ConvertFrom-SecureString -AsPlainText (pwsh 7 only)",
    r"Get-FileHash|Import-PowerShellDataFile": "a cmdlet 5.1 loses with a pwsh 7 PSModulePath",
    r"(?<![-\w])-match\b|(?<![-\w])-eq\b.*'[A-Za-z]": "case-insensitive match on text: use -cmatch / -ceq",
}


def test_installer_files_are_ascii():
    assert INSTALLER_FILES, "nothing in installer/windows"
    for path in INSTALLER_FILES:
        path.read_bytes().decode("ascii")  # raises with the offending position


@pytest.mark.parametrize("pattern", FORBIDDEN, ids=list(FORBIDDEN.values()))
def test_no_syntax_windows_powershell_lacks(pattern):
    for path in INSTALLER_FILES:
        if path.suffix in {".ps1", ".psm1"}:
            for n, line in enumerate(path.read_text(encoding="ascii").splitlines(), 1):
                if not line.lstrip().startswith("#"):
                    assert not re.search(pattern, line), f"{path.name}:{n}: {FORBIDDEN[pattern]}"


def test_every_script_parses(shell):
    files = [str(p) for p in INSTALLER_FILES if p.suffix in {".ps1", ".psm1"}]
    script = (
        "$bad = @(); foreach ($f in ($env:FILES -split [IO.Path]::PathSeparator)) { $t = $null; $e = $null; "
        "[void][System.Management.Automation.Language.Parser]::ParseFile($f, [ref]$t, [ref]$e); "
        "foreach ($x in $e) { $bad += ('{0}: {1}' -f $f, $x.Message) } }; ConvertTo-Json -InputObject @($bad) -Compress"
    )
    assert ps(shell, script, FILES=os.pathsep.join(files)) == []
```

The `-eq` pattern in `FORBIDDEN` is a heuristic for a string compare. If it flags a numeric or `$null` comparison, rewrite that line with `-ceq`, which is equally correct for numbers. Do not loosen the pattern.

- [ ] **Step 3: Run the tests and confirm they fail**

Run: `uv run -q --no-project --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_installer_checks.py`
Expected: FAIL with `Import-Module ... was not loaded because no valid module file was found` in each `ps()` assertion, and `AssertionError: nothing in installer/windows`.

- [ ] **Step 4: Write the module**

Create `installer/windows/FleetInstaller.psm1`:

```powershell
# FleetInstaller.psm1: the logic of the contributor installer (ADR 0044; spec
# docs/superpowers/specs/2026-12-01-contributor-installer-design.md), shared by install.ps1, start.ps1 and
# uninstall.ps1, and tested from scripts/tests with pwsh and, where it exists, Windows PowerShell 5.1.
#
# Rules for this folder (scripts/tests/test_installer_checks.py checks them):
# - Windows PowerShell 5.1 is the target: every Windows 10 and 11 has it, pwsh 7 is optional. No ??, ?., ternary,
#   && or ||; no ConvertFrom-Json -AsHashtable or -Depth; no ConvertFrom-SecureString -AsPlainText; no
#   Get-FileHash (5.1 loses it when it inherits pwsh 7's PSModulePath).
# - ASCII only: 5.1 reads a .ps1 without a BOM in the ANSI code page. A check mark is [char]0x2713.
# - Match text with -cmatch / -ceq and end patterns with \z: -match and -eq ignore case, and $ also matches
#   before a trailing newline.
# - pwsh 7 parses JSON numbers as Int64 and ISO date strings as DateTime; 5.1 gives Int32 and String.

$script:NamePattern = '^[a-z0-9-]{1,32}\z'
$script:TokenPattern = '^[A-Za-z0-9_-]{43}\z'
$script:HostPattern = '^[a-z0-9]([a-z0-9.-]*[a-z0-9])?\z'
$script:BrokerUrlPattern = '^https://[a-z0-9]([a-z0-9.-]*[a-z0-9])?\z'
$script:MinVramBytes = 8GB
$script:MaxInviteChars = 4096
$script:Invariant = [System.Globalization.CultureInfo]::InvariantCulture

function New-Verdict {
    param([bool]$Ok, [string]$Message)
    [pscustomobject]@{ Ok = $Ok; Message = $Message }
}

function Format-Gigabytes {
    param([long]$Bytes)
    ([math]::Round($Bytes / 1GB, 1)).ToString('0.#', $script:Invariant)
}

function Test-BrokerUrl {
    param([AllowNull()][object]$Url)
    return (($Url -is [string]) -and ($Url -cmatch $script:BrokerUrlPattern))
}

function Test-Invite {
    <# The invite's text against the installer's own broker URL (spec section 2). On any failure, Name and Token
       are $null: nothing from a refused invite is kept. #>
    param(
        [Parameter(Mandatory)][AllowEmptyString()][string]$Text,
        [Parameter(Mandatory)][string]$BrokerUrl
    )
    $refuse = {
        param([string]$Why)
        [pscustomobject]@{ Ok = $false; Message = $Why; Name = $null; Token = $null }
    }
    $again = ' Ask the maintainer for a new invite.'
    if ($Text.Length -gt $script:MaxInviteChars) { return & $refuse ('This file is too large to be an invite.' + $again) }
    try { $o = $Text | ConvertFrom-Json -ErrorAction Stop } catch { $o = $null }
    if ($null -eq $o -or $o -isnot [System.Management.Automation.PSCustomObject]) {
        return & $refuse ('This invite file is damaged.' + $again)
    }
    $keys = @($o.PSObject.Properties | ForEach-Object { $_.Name })
    $missing = @('v', 'broker_url', 'name', 'token' | Where-Object { $keys -cnotcontains $_ })
    if ($keys.Count -ne 4 -or $missing.Count -ne 0) { return & $refuse ('This invite file has unexpected contents.' + $again) }
    $v = $o.v
    if (-not (($v -is [int] -or $v -is [long]) -and $v -eq 1)) {
        return & $refuse 'This invite is for another version of the installer. Ask the maintainer for the current installer.'
    }
    if (-not (($o.broker_url -is [string]) -and ($o.broker_url -ceq $BrokerUrl))) {
        return & $refuse 'This invite was not made for this installer (it names a different fleet). Ask the maintainer.'
    }
    if (-not (($o.name -is [string]) -and ($o.name -cmatch $script:NamePattern))) { return & $refuse ('This invite has an invalid name.' + $again) }
    if (-not (($o.token -is [string]) -and ($o.token -cmatch $script:TokenPattern))) { return & $refuse ('This invite has an invalid token.' + $again) }
    [pscustomobject]@{ Ok = $true; Message = "Invite for '$($o.name)' accepted."; Name = $o.name; Token = $o.token }
}

function Get-GpuVendor {
    param([AllowEmptyString()][string]$Name, [AllowEmptyString()][string]$Compatibility)
    $text = "$Compatibility $Name"
    if ($text -cmatch 'NVIDIA') { return 'nvidia' }
    if ($text -cmatch 'Advanced Micro Devices|\bAMD\b|Radeon') { return 'amd' }
    return $null
}

function Get-GpuVerdict {
    <# The GPU the fleet can use, from adapters shaped like Get-GpuInventory's output: NVIDIA or AMD with at least
       8 GB of memory (spec section 1). With several, the biggest wins. #>
    param([Parameter(Mandatory)][AllowEmptyCollection()][object[]]$Adapters)
    $usable = @()
    foreach ($a in $Adapters) {
        if ($null -eq $a) { continue }
        $vendor = Get-GpuVendor -Name ([string]$a.Name) -Compatibility ([string]$a.AdapterCompatibility)
        if ($null -eq $vendor) { continue }
        $usable += [pscustomobject]@{ Name = [string]$a.Name; Vendor = $vendor; VramBytes = (ConvertTo-ByteCount $a.VramBytes) }
    }
    $none = [pscustomobject]@{ Ok = $false; Message = ''; Vendor = $null; Name = $null; VramBytes = [long]0 }
    if ($usable.Count -eq 0) {
        $none.Message = 'No NVIDIA or AMD graphics card was found; the fleet needs one with at least 8 GB of memory. Nothing was downloaded.'
        return $none
    }
    $best = $usable | Sort-Object -Property VramBytes -Descending | Select-Object -First 1
    if ($best.VramBytes -lt $script:MinVramBytes) {
        $none.Message = "Your $($best.Name) has $(Format-Gigabytes $best.VramBytes) GB of graphics memory; the fleet needs at least 8 GB. Nothing was downloaded."
        return $none
    }
    [pscustomobject]@{
        Ok = $true; Vendor = $best.Vendor; Name = $best.Name; VramBytes = $best.VramBytes
        Message = "Found $($best.Name) with $(Format-Gigabytes $best.VramBytes) GB."
    }
}

function ConvertTo-ByteCount {
    # A memory size from WMI or the display driver's registry key: a number, an 8-byte QWORD as bytes, or 4 bytes.
    param([AllowNull()][object]$Value)
    if ($null -eq $Value) { return [long]0 }
    if ($Value -is [byte[]]) {
        if ($Value.Length -ge 8) { return [BitConverter]::ToInt64($Value, 0) }
        if ($Value.Length -ge 4) { return [long][BitConverter]::ToUInt32($Value, 0) }
        return [long]0
    }
    try { return [long]$Value } catch { return [long]0 }
}

function Test-FreeDisk {
    param([Parameter(Mandatory)][long]$FreeBytes, [Parameter(Mandatory)][long]$NeededBytes)
    if ($FreeBytes -ge $NeededBytes) { return New-Verdict $true 'Enough free disk space.' }
    New-Verdict $false ("This needs $(Format-Gigabytes $NeededBytes) GB free on the drive with your user profile; " +
        "it has $(Format-Gigabytes $FreeBytes) GB. Nothing was downloaded.")
}

function Test-FileHash {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Sha256)
    if ($Sha256 -cnotmatch '^[0-9a-f]{64}\z') { throw "Not a lower-case SHA-256: $Sha256" }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = [System.IO.File]::OpenRead($Path)
    try { $bytes = $sha.ComputeHash($stream) } finally { $stream.Dispose(); $sha.Dispose() }
    $got = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    return ($got -ceq $Sha256)
}

$script:CurlDownload = {
    param([string]$Url, [string]$OutFile)
    # curl.exe ships with Windows 10 1803 and later. --continue-at - resumes the .part file after a dropped
    # connection; --fail turns an HTTP error into an exit status.
    & curl.exe --fail --location --retry 3 --continue-at - --output $OutFile $Url
    if ($LASTEXITCODE -eq 22) { Remove-Item -LiteralPath $OutFile -Force -ErrorAction SilentlyContinue }
    if ($LASTEXITCODE -ne 0) { throw "Download failed (curl exit $LASTEXITCODE): $Url" }
}

function Save-PinnedFile {
    <# Downloads $Url to $Path only if the bytes have the pinned SHA-256. A file already there with the right hash
       is kept (a re-run downloads nothing twice); anything else is deleted. #>
    param(
        [Parameter(Mandatory)][string]$Url,
        [Parameter(Mandatory)][string]$Sha256,
        [Parameter(Mandatory)][string]$Path,
        [scriptblock]$Download = $script:CurlDownload
    )
    if (Test-FileHash -Path $Path -Sha256 $Sha256) { return }
    $part = "$Path.part"
    & $Download $Url $part
    if (-not (Test-FileHash -Path $part -Sha256 $Sha256)) {
        Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
        throw "The download of $Url does not match its pinned SHA-256; it was deleted and nothing was installed from it. Try again later; if it repeats, tell the maintainer."
    }
    Move-Item -LiteralPath $part -Destination $Path -Force
}

Export-ModuleMember -Function *-*
```

- [ ] **Step 5: Run the tests and confirm they pass**

Run: `uv run -q --no-project --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_installer_checks.py`
Expected: all pass, once per installed shell. The ids end in `[pwsh-...]` and, on Windows, `[powershell-...]`. Fix the module, never the test, if 5.1 and pwsh 7 disagree.

- [ ] **Step 6: Commit**

```bash
git add installer/windows/FleetInstaller.psm1 scripts/tests/pwsh.py scripts/tests/test_installer_checks.py
git commit -q -F - <<'EOF'
feat(installer): checks before any download: invite, GPU, disk, pinned hashes (ADR 0044)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 9: Installer: `pins.json`, `install.ps1`, `install.cmd`

**Files:**
- Create: `installer/windows/pins.json`, `installer/windows/install.ps1`, `installer/windows/install.cmd`
- Modify: `installer/windows/FleetInstaller.psm1` (append install-time functions before `Export-ModuleMember`)
- Create: `scripts/tests/test_installer_install.py`

**Interfaces:**
- Consumes: everything from Task 8.
- Produces:
  - `pins.json` keys: `version`, `broker_url`, `results_host`, `wheel.file`, `wheel.sha256`, `python`, `model`, `ollama_version`, `uv.{url,sha256}`, `ollama.{url,sha256}`, `ollama_rocm.{url,sha256}`. Five release placeholders: `__VERSION__`, `__BROKER_URL__`, `__RESULTS_HOST__`, `__WHEEL_FILE__` and `__WHEEL_SHA256__`.
  - `Read-Pins -Path <string> -> pscustomobject`
  - `Test-ReleasePins -Pins <object> -> string[]` (the fields not ready; empty when ready)
  - `Get-GpuInventory -> object[]`
  - `Expand-PinnedZip -Zip -Destination [-Keep]`
  - `Protect-FleetToken -Token -Path`, `Unprotect-FleetToken -Path -> string`
  - `New-FleetShortcuts -AppDir`, `Remove-FleetShortcuts`
  - `Stop-PrivateOllama -Root`
  - `Enter-FleetLock -> System.Threading.Mutex | $null`
  - The marker file `%LOCALAPPDATA%\FleetWorker\.fleetworker`, and the layout `app\`, `downloads\`, `logs\`, `models\`, `results\`, `uv\`, `python\`, `venv\` and `ollama\` (`ollama\fleet-version.txt`) plus `token.dpapi`.
  - The zip layout `install.ps1` expects next to itself: `FleetInstaller.psm1`, `pins.json`, `requirements.txt`, `<wheel file>`, `start.ps1`, `uninstall.ps1` and the invite (`*.fleetinvite`).

- [ ] **Step 1: Write the failing tests**

Create `scripts/tests/test_installer_install.py`:

```python
"""The installer's pins and install.ps1 (ADR 0044, spec section 1): every download pinned by SHA-256, the broker
URL pinned at build time, versions as the spec and models.lock say."""

import json
import re
import sys

import pytest
from pwsh import ROOT, SHELLS, WIN, ps, shell_id

PINS = json.loads((WIN / "pins.json").read_text(encoding="utf-8"))
INSTALL = (WIN / "install.ps1").read_text(encoding="ascii")
CMD = (WIN / "install.cmd").read_text(encoding="ascii")
PLACEHOLDERS = {
    "__VERSION__",
    "__BROKER_URL__",
    "__RESULTS_HOST__",
    "__WHEEL_FILE__",
    "__WHEEL_SHA256__",
}


def test_versions_and_hashes_are_the_specs():
    assert PINS["uv"] == {
        "url": "https://github.com/astral-sh/uv/releases/download/0.13.10/uv-x86_64-pc-windows-msvc.zip",
        "sha256": "297b3881fe1adfb922becc2c1613202abb41dc83ea5ff43d472aa087ca1f8683",
    }
    assert PINS["ollama_version"] == "v0.40.19"
    assert PINS["ollama"] == {
        "url": "https://github.com/ollama/ollama/releases/download/v0.40.19/ollama-windows-amd64.zip",
        "sha256": "0114b9f103d783b96f14390cf7f11d0fa360040b3ee9941f370fdee503cca308",
    }
    assert PINS["ollama_rocm"] == {
        "url": "https://github.com/ollama/ollama/releases/download/v0.40.19/ollama-windows-amd64-rocm.zip",
        "sha256": "135c1538d578c7abb5042e7392f1ce98fbed77cdfaf74a8e586d25bd05806349",
    }
    assert PINS["python"] == "3.12"
    (model,) = json.loads(
        (ROOT / "worker/src/fleet_worker/models.lock").read_text(encoding="utf-8")
    )
    assert PINS["model"] == model


def test_the_release_values_are_placeholders_in_the_repo():
    # The broker URL and the bucket never enter this public repository (scripts/build-installer.ps1).
    values = {
        PINS["version"],
        PINS["broker_url"],
        PINS["results_host"],
        PINS["wheel"]["file"],
        PINS["wheel"]["sha256"],
    }
    assert values == PLACEHOLDERS


def test_every_download_is_pinned():
    pinned = {PINS[k]["url"] for k in ("uv", "ollama", "ollama_rocm")}
    for name in ("uv", "ollama", "ollama_rocm"):
        assert re.fullmatch(r"[0-9a-f]{64}", PINS[name]["sha256"])
    # A URL literal: a dotted host name (so regex patterns like https://[a-z0-9] and URLs built from
    # variables like http://$ollamaHost are not URLs), then an optional port and path.
    url = re.compile(r"https?://[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?::\d+)?(?:/[^\s'\"`)]*)?")
    for path in WIN.iterdir():
        if path.suffix in {".ps1", ".psm1", ".cmd"}:
            urls = set(url.findall(path.read_text(encoding="ascii")))
            loopback = {u for u in urls if re.match(r"http://127\.0\.0\.1:(11434|11535)\b", u)}
            assert urls - loopback - pinned == set(), (
                path.name
            )  # every download comes from pins.json
    assert "Save-PinnedFile -Url $pins.uv.url -Sha256 $pins.uv.sha256" in INSTALL
    assert "Save-PinnedFile -Url $pins.ollama.url -Sha256 $pins.ollama.sha256" in INSTALL
    assert "Save-PinnedFile -Url $pins.ollama_rocm.url -Sha256 $pins.ollama_rocm.sha256" in INSTALL
    assert "--require-hashes" in INSTALL and "--only-binary" in INSTALL
    assert "Test-FileHash -Path $wheel -Sha256 $pins.wheel.sha256" in INSTALL


def test_the_invite_is_checked_against_the_pinned_url_before_hardware_and_downloads():
    assert "-BrokerUrl $pins.broker_url" in INSTALL
    assert (
        INSTALL.index("Test-Invite")
        < INSTALL.index("Get-GpuVerdict")
        < INSTALL.index("Save-PinnedFile")
    )
    # the token is stored and the invite deleted only at the very end, so a failed install can be re-run
    assert INSTALL.index("Protect-FleetToken") > INSTALL.rindex("Save-PinnedFile")
    assert INSTALL.index("Protect-FleetToken") < INSTALL.index(
        "Remove-Item -LiteralPath $inviteFile"
    )


def test_install_cmd_uses_windows_powershell_with_a_clean_module_path():
    assert 'set "PSModulePath="' in CMD
    assert r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" in CMD
    assert "-ExecutionPolicy Bypass" in CMD and '"%~dp0install.ps1" %*' in CMD


@pytest.mark.skipif(not SHELLS, reason="PowerShell (pwsh or powershell) is not installed")
@pytest.mark.parametrize("shell", SHELLS, ids=shell_id)
def test_release_pins_refuse_placeholders_and_accept_a_built_set(shell, tmp_path):
    built = json.loads(json.dumps(PINS))
    built.update(
        version="0.0.6",
        broker_url="https://fleet-broker-abc123-uc.a.run.app",
        results_host="bucket.s3.amazonaws.com",
    )
    built["wheel"] = {"file": "fleet_worker-0.0.6-py3-none-any.whl", "sha256": "a" * 64}
    good = tmp_path / "good.json"
    good.write_text(json.dumps(built), encoding="utf-8")
    script = (
        "@{ repo = @(Test-ReleasePins -Pins (Read-Pins -Path $env:REPO)); built = @(Test-ReleasePins -Pins (Read-Pins -Path $env:BUILT)) }"
        " | ConvertTo-Json -Compress"
    )
    got = ps(shell, script, REPO=str(WIN / "pins.json"), BUILT=str(good))
    assert sorted(got["repo"]) == [
        "broker_url",
        "results_host",
        "version",
        "wheel.file",
        "wheel.sha256",
    ]
    assert got["built"] == []


@pytest.mark.skipif(sys.platform != "win32" or not SHELLS, reason="DPAPI is Windows-only")
@pytest.mark.parametrize("shell", SHELLS, ids=shell_id)
def test_the_token_round_trips_through_dpapi_and_is_not_stored_in_clear(shell, tmp_path):
    token = "A" * 21 + "-" + "b" * 20 + "_"
    path = tmp_path / "token.dpapi"
    got = ps(
        shell,
        "Protect-FleetToken -Token $env:T -Path $env:P; Unprotect-FleetToken -Path $env:P | ConvertTo-Json",
        T=token,
        P=str(path),
    )
    assert got == token and token not in path.read_text(encoding="utf-8")
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run -q --no-project --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_installer_install.py`
Expected: collection ERROR `FileNotFoundError: ... installer/windows/pins.json`.

- [ ] **Step 3: Write `pins.json`**

```json
{
  "version": "__VERSION__",
  "broker_url": "__BROKER_URL__",
  "results_host": "__RESULTS_HOST__",
  "wheel": { "file": "__WHEEL_FILE__", "sha256": "__WHEEL_SHA256__" },
  "python": "3.12",
  "model": "qwen3-vl:8b-instruct",
  "ollama_version": "v0.40.19",
  "uv": {
    "url": "https://github.com/astral-sh/uv/releases/download/0.13.10/uv-x86_64-pc-windows-msvc.zip",
    "sha256": "297b3881fe1adfb922becc2c1613202abb41dc83ea5ff43d472aa087ca1f8683"
  },
  "ollama": {
    "url": "https://github.com/ollama/ollama/releases/download/v0.40.19/ollama-windows-amd64.zip",
    "sha256": "0114b9f103d783b96f14390cf7f11d0fa360040b3ee9941f370fdee503cca308"
  },
  "ollama_rocm": {
    "url": "https://github.com/ollama/ollama/releases/download/v0.40.19/ollama-windows-amd64-rocm.zip",
    "sha256": "135c1538d578c7abb5042e7392f1ce98fbed77cdfaf74a8e586d25bd05806349"
  }
}
```

The SHA-256s come from GitHub's asset digests, read on 2026-12-01. The uv one was also checked against the release's own `.sha256` sidecar. To bump a pin, update these with:
`gh release view <tag> -R <owner>/<repo> --json assets --jq '.assets[] | select(.name | test("windows")) | {name, digest}'`.

- [ ] **Step 4: Append the install-time functions to the module** (before `Export-ModuleMember`)

```powershell
function Read-Pins {
    param([Parameter(Mandatory)][string]$Path)
    [System.IO.File]::ReadAllText($Path) | ConvertFrom-Json
}

function Test-ReleasePins {
    <# The fields of pins.json that are not ready for release (empty when ready). The repo's copy has
       placeholders; scripts/build-installer.ps1 fills them for one worker-v* release. #>
    param([Parameter(Mandatory)][object]$Pins)
    $notReady = @()
    if (-not (Test-BrokerUrl $Pins.broker_url)) { $notReady += 'broker_url' }
    if ([string]$Pins.results_host -cnotmatch $script:HostPattern) { $notReady += 'results_host' }
    if ([string]$Pins.version -cnotmatch '^\d+\.\d+\.\d+\z') { $notReady += 'version' }
    if ([string]$Pins.wheel.file -cnotmatch '^fleet_worker-\d+\.\d+\.\d+-py3-none-any\.whl\z') { $notReady += 'wheel.file' }
    if ([string]$Pins.wheel.sha256 -cnotmatch '^[0-9a-f]{64}\z') { $notReady += 'wheel.sha256' }
    foreach ($k in 'uv', 'ollama', 'ollama_rocm') {
        $entry = $Pins.$k
        if ($null -eq $entry -or [string]$entry.sha256 -cnotmatch '^[0-9a-f]{64}\z' -or
            [string]$entry.url -cnotmatch '^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/releases/download/') {
            $notReady += $k
        }
    }
    return $notReady
}

function Get-GpuInventory {
    # Win32_VideoController.AdapterRAM is a 32-bit field: it reads 4 GB or less for any bigger card. The display
    # driver's registry key has the real size as a 64-bit value, readable without admin rights.
    $class = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
    $sizes = @{}
    Get-ChildItem -LiteralPath $class -ErrorAction SilentlyContinue | ForEach-Object {
        $p = Get-ItemProperty -LiteralPath $_.PSPath -ErrorAction SilentlyContinue
        if ($null -ne $p) {
            $names = @($p.PSObject.Properties | ForEach-Object { $_.Name })
            if ($names -ccontains 'DriverDesc' -and $names -ccontains 'HardwareInformation.qwMemorySize') {
                $sizes[[string]$p.DriverDesc] = ConvertTo-ByteCount $p.'HardwareInformation.qwMemorySize'
            }
        }
    }
    Get-CimInstance -ClassName Win32_VideoController | ForEach-Object {
        $name = [string]$_.Name
        $vram = ConvertTo-ByteCount $_.AdapterRAM
        if ($sizes.ContainsKey($name)) { $vram = $sizes[$name] }
        [pscustomobject]@{ Name = $name; AdapterCompatibility = [string]$_.AdapterCompatibility; VramBytes = $vram }
    }
}

function Expand-PinnedZip {
    # tar.exe (bsdtar, Windows 10 1803+) reads zip, refuses absolute and .. paths, and is far faster than
    # Expand-Archive on 5.1 for Ollama's 1.7 GB. -Keep: extract over what is there (the ROCm part).
    param([Parameter(Mandatory)][string]$Zip, [Parameter(Mandatory)][string]$Destination, [switch]$Keep)
    if (-not $Keep -and (Test-Path -LiteralPath $Destination)) { Remove-Item -LiteralPath $Destination -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    & tar.exe -xf $Zip -C $Destination
    if ($LASTEXITCODE -ne 0) { throw "Could not unpack $Zip (tar exit $LASTEXITCODE)." }
}

function Protect-FleetToken {
    # DPAPI for the current Windows user (ConvertFrom-SecureString without -Key): only this user on this PC can
    # read it back. The plain token never touches the disk.
    param([Parameter(Mandatory)][string]$Token, [Parameter(Mandatory)][string]$Path)
    $secure = ConvertTo-SecureString -String $Token -AsPlainText -Force
    [System.IO.File]::WriteAllText($Path, (ConvertFrom-SecureString -SecureString $secure), (New-Object System.Text.UTF8Encoding $false))
}

function Unprotect-FleetToken {
    param([Parameter(Mandatory)][string]$Path)
    $secure = ConvertTo-SecureString -String ([System.IO.File]::ReadAllText($Path).Trim())
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return [System.Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}

function Get-FleetShortcutFolder { Join-Path ([Environment]::GetFolderPath('Programs')) 'Fleet' }

function New-FleetShortcuts {
    # Start menu, this user only. File names cannot hold ':' on Windows, hence "Fleet - ...".
    param([Parameter(Mandatory)][string]$AppDir)
    $folder = Get-FleetShortcutFolder
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
    $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $links = [ordered]@{ 'Fleet - contribute GPU' = 'start.ps1'; 'Fleet - uninstall' = 'uninstall.ps1' }
    $shell = New-Object -ComObject WScript.Shell
    foreach ($name in $links.Keys) {
        $lnk = $shell.CreateShortcut((Join-Path $folder ($name + '.lnk')))
        $lnk.TargetPath = $powershell
        $lnk.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $AppDir $links[$name]) + '"'
        $lnk.WorkingDirectory = $AppDir
        $lnk.Save()
    }
}

function Remove-FleetShortcuts {
    $folder = Get-FleetShortcutFolder
    if (Test-Path -LiteralPath $folder) { Remove-Item -LiteralPath $folder -Recurse -Force }
}

function Stop-PrivateOllama {
    # Only processes running from FleetWorker\ollama: the contributor's own Ollama, if any, is left alone.
    param([Parameter(Mandatory)][string]$Root)
    $dir = (Join-Path $Root 'ollama') + [System.IO.Path]::DirectorySeparatorChar
    Get-Process -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and $_.Path.StartsWith($dir, [System.StringComparison]::OrdinalIgnoreCase) } |
        Stop-Process -Force -ErrorAction SilentlyContinue
}

function Enter-FleetLock {
    # One Fleet window, installer or uninstaller at a time for this Windows user. The held mutex, or $null.
    $created = $false
    $mutex = New-Object System.Threading.Mutex($true, 'Local\FleetWorker', [ref]$created)
    if ($created) { return $mutex }
    $mutex.Dispose()
    return $null
}
```

- [ ] **Step 5: Write `install.cmd`**

```bat
@echo off
rem Fleet contributor installer (ADR 0044). Put your .fleetinvite file next to this file (or drag it onto it)
rem and double-click. Windows PowerShell 5.1 runs install.ps1 with the execution policy relaxed for this one
rem process. PSModulePath is cleared so a pwsh 7 window's module folders cannot break 5.1's cmdlets.
set "PSModulePath="
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
```

- [ ] **Step 6: Write `install.ps1`**

```powershell
<#
Fleet contributor installer (ADR 0044; spec docs/superpowers/specs/2026-12-01-contributor-installer-design.md).
Started by install.cmd. Installs under %LOCALAPPDATA%\FleetWorker for this Windows user, without admin rights;
every download is checked against a SHA-256 in pins.json before it is used. Running a newer installer over an old
install updates it and keeps the token and the model.
#>
param(
    [Parameter(Position = 0)][string]$Invite,  # the .fleetinvite; default: the one next to this script
    [switch]$TestMode                          # Windows Sandbox test: no GPU check, no ROCm (docs/runbook.md)
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Import-Module (Join-Path $PSScriptRoot 'FleetInstaller.psm1') -Force
$pins = Read-Pins -Path (Join-Path $PSScriptRoot 'pins.json')

function Stop-Install([string]$Message) {
    Write-Host ''
    Write-Host $Message -ForegroundColor Yellow
    [void](Read-Host 'Press Enter to close')
    exit 1
}
function Assert-Exit([string]$What) {
    if ($LASTEXITCODE -ne 0) { Stop-Install "$What failed (exit $LASTEXITCODE). Run install.cmd again; if it repeats, send the maintainer a screenshot." }
}

$notReady = @(Test-ReleasePins -Pins $pins)
if ($notReady.Count -gt 0) { Stop-Install "This installer was not built for release ($($notReady -join ', ')). Ask the maintainer for the release zip." }
$lock = Enter-FleetLock
if ($null -eq $lock) { Stop-Install 'Fleet is running. Close its window (Ctrl+C), then run install.cmd again.' }

$root = Join-Path $env:LOCALAPPDATA 'FleetWorker'
$tokenFile = Join-Path $root 'token.dpapi'
$updating = Test-Path -LiteralPath $tokenFile

# 1. The invite, before anything else: a bad one costs nothing.
$inviteFile = $null
$accepted = $null
if ($Invite) {
    $inviteFile = (Resolve-Path -LiteralPath $Invite).ProviderPath
} else {
    $found = @(Get-ChildItem -LiteralPath $PSScriptRoot -Filter '*.fleetinvite' -File)
    if ($found.Count -gt 1) { Stop-Install 'There is more than one .fleetinvite file next to the installer. Keep only yours and run install.cmd again.' }
    if ($found.Count -eq 1) { $inviteFile = $found[0].FullName }
}
if ($inviteFile) {
    if ((Get-Item -LiteralPath $inviteFile).Length -gt 4096) { Stop-Install 'That file is too large to be an invite.' }
    $accepted = Test-Invite -Text ([System.IO.File]::ReadAllText($inviteFile)) -BrokerUrl $pins.broker_url
    if (-not $accepted.Ok) { Stop-Install $accepted.Message }
    Write-Host $accepted.Message
} elseif (-not $updating) {
    Stop-Install 'Put the .fleetinvite file you were sent next to install.cmd, then run install.cmd again.'
}

# 2. The hardware, before any download (spec section 1).
$gpu = $null
if (-not $TestMode) {
    $gpu = Get-GpuVerdict -Adapters @(Get-GpuInventory)
    if (-not $gpu.Ok) { Stop-Install $gpu.Message }
    Write-Host $gpu.Message
}
$needed = 12GB
if ($updating) { $needed = 3GB }
$drive = New-Object System.IO.DriveInfo ([System.IO.Path]::GetPathRoot($env:LOCALAPPDATA))
$disk = Test-FreeDisk -FreeBytes $drive.AvailableFreeSpace -NeededBytes $needed
if (-not $disk.Ok) { Stop-Install $disk.Message }

# 3. Folders, and the marker uninstall.ps1 insists on before it deletes anything.
foreach ($d in 'app', 'downloads', 'logs', 'models', 'results') { New-Item -ItemType Directory -Force -Path (Join-Path $root $d) | Out-Null }
[System.IO.File]::WriteAllText((Join-Path $root '.fleetworker'), $pins.version)
$downloads = Join-Path $root 'downloads'
Stop-PrivateOllama -Root $root

# 4. uv, Python 3.12 and the worker, all hash-checked.
Write-Host 'Downloading uv (16 MB)...'
$uvZip = Join-Path $downloads 'uv.zip'
Save-PinnedFile -Url $pins.uv.url -Sha256 $pins.uv.sha256 -Path $uvZip
Expand-PinnedZip -Zip $uvZip -Destination (Join-Path $root 'uv')
$uv = (Get-ChildItem -LiteralPath (Join-Path $root 'uv') -Recurse -Filter 'uv.exe' | Select-Object -First 1).FullName
$env:UV_NO_CONFIG = '1'  # ignore any uv.toml this user has
$env:UV_PYTHON_INSTALL_DIR = Join-Path $root 'python'
$env:UV_CACHE_DIR = Join-Path $downloads 'uv-cache'
Write-Host "Installing Python $($pins.python)..."
& $uv python install $pins.python
Assert-Exit 'Installing Python'
$venv = Join-Path $root 'venv'
& $uv venv --clear --python $pins.python $venv
Assert-Exit 'Making the virtual environment'
$python = Join-Path $venv 'Scripts\python.exe'
Write-Host 'Installing the worker and its dependencies (about 150 MB)...'
& $uv pip install --python $python --require-hashes --only-binary ':all:' -r (Join-Path $PSScriptRoot 'requirements.txt')
Assert-Exit 'Installing the dependencies'
$wheel = Join-Path $PSScriptRoot $pins.wheel.file
if (-not (Test-FileHash -Path $wheel -Sha256 $pins.wheel.sha256)) { Stop-Install 'The worker package in this zip does not match its pinned SHA-256. Ask the maintainer for a fresh copy.' }
& $uv pip install --python $python --no-deps --only-binary ':all:' $wheel
Assert-Exit 'Installing the worker'

# 5. The private Ollama (spec section 1): its own copy, so the contributor's Ollama, if any, is untouched.
$ollamaDir = Join-Path $root 'ollama'
$flavour = 'cuda'
if ($null -ne $gpu -and $gpu.Vendor -ceq 'amd') { $flavour = 'rocm' }
$want = "$($pins.ollama_version) $flavour"
$stamp = Join-Path $ollamaDir 'fleet-version.txt'
$have = ''
if (Test-Path -LiteralPath $stamp) { $have = [System.IO.File]::ReadAllText($stamp).Trim() }
if ($have -cne $want) {
    Write-Host 'Downloading Ollama (1.7 GB; this takes a while)...'
    $zip = Join-Path $downloads 'ollama.zip'
    Save-PinnedFile -Url $pins.ollama.url -Sha256 $pins.ollama.sha256 -Path $zip
    Expand-PinnedZip -Zip $zip -Destination $ollamaDir
    Remove-Item -LiteralPath $zip -Force
    if ($flavour -ceq 'rocm') {
        Write-Host 'Downloading the AMD part of Ollama (270 MB)...'
        $rocm = Join-Path $downloads 'ollama-rocm.zip'
        Save-PinnedFile -Url $pins.ollama_rocm.url -Sha256 $pins.ollama_rocm.sha256 -Path $rocm
        Expand-PinnedZip -Zip $rocm -Destination $ollamaDir -Keep
        Remove-Item -LiteralPath $rocm -Force
    }
    [System.IO.File]::WriteAllText($stamp, $want)
}

# 6. The app files and the shortcuts.
foreach ($f in 'start.ps1', 'uninstall.ps1', 'FleetInstaller.psm1', 'pins.json') {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $f) -Destination (Join-Path $root 'app') -Force
}
Get-ChildItem -LiteralPath (Join-Path $root 'app') -File | Unblock-File
New-FleetShortcuts -AppDir (Join-Path $root 'app')

# 7. Last: the token, stored with DPAPI for this Windows user; then the invite is deleted (spec section 2).
if ($null -ne $accepted) {
    Protect-FleetToken -Token $accepted.Token -Path $tokenFile
    $accepted = $null
    Remove-Item -LiteralPath $inviteFile -Force
}
$lock.ReleaseMutex()
$lock.Dispose()
Write-Host ''
Write-Host 'Installed.' -ForegroundColor Green
Write-Host "Start 'Fleet - contribute GPU' from the Start menu. The first start downloads the model (about 6 GB)."
[void](Read-Host 'Press Enter to close')
```

- [ ] **Step 7: Run the installer tests and the module rules**

Run: `uv run -q --no-project --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_installer_install.py scripts/tests/test_installer_checks.py`
Expected: all pass. The DPAPI test is skipped on Linux.

- [ ] **Step 8: Commit**

```bash
git add installer/windows scripts/tests/test_installer_install.py
git commit -q -F - <<'EOF'
feat(installer): install.ps1 with every download pinned in pins.json (ADR 0044)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 10: Installer: `start.ps1`, `uninstall.ps1`

**Files:**
- Create: `installer/windows/start.ps1`, `installer/windows/uninstall.ps1`
- Modify: `installer/windows/FleetInstaller.psm1` (append run-time functions before `Export-ModuleMember`)
- Create: `scripts/tests/test_installer_run.py`

**Interfaces:**
- Consumes: Task 8 and 9 functions; the worker's log lines `"worker started: ..."`, `"job leased"`, `"job completed"`, `"job completed from a stored result"`, `"job failed: <reason>"`, `"job not completed, ..."`, `"lease lost on ..."`, `"broker unavailable: ..."` and `"received signal N: stopping after the current job"`, each a JSON object with `ts`, `message` and optional `job_id`; the exit statuses 0, 3, 4 and 130 (Tasks 4-6).
- Produces:
  - `New-JobLineState [-DoneToday int] -> hashtable{Leased; DoneToday}`
  - `Format-JobLine -Line <string> -State <hashtable> -> string|$null`
  - `Get-DoneToday -Path -> int`
  - `Read-WorkerOutput -Process <obj with StandardOutput.ReadLine()> -State -Log <TextWriter>`
  - `Get-ExitMessage -Code <int> -LogPath <string> -> string`
  - `Get-OllamaJson -Uri -> object|$null`
  - `Wait-Ollama -Uri [-Seconds] -> bool`
  - `Get-OllamaBusyVerdict -Ps <object|null> -> {Ok; Message}`
  - `Get-OffloadVerdict -Ps <object> -Model <string> -> {Ok; Message}`
  - `Test-UninstallTarget -Path -LocalAppData -> bool`

- [ ] **Step 1: Write the failing tests**

Create `scripts/tests/test_installer_run.py`:

```python
"""start.ps1 and uninstall.ps1 (ADR 0044, spec section 3): one human line per job, exit messages, the private
Ollama in its own console, the token only in the worker's environment, and an uninstall that cannot miss."""

import json

import pytest
from pwsh import SHELLS, WIN, ps, run_ps, shell_id

START = (WIN / "start.ps1").read_text(encoding="ascii")
UNINSTALL = (WIN / "uninstall.ps1").read_text(encoding="ascii")
needs_ps = pytest.mark.skipif(not SHELLS, reason="PowerShell (pwsh or powershell) is not installed")


@pytest.fixture(scope="module", params=SHELLS, ids=shell_id)
def shell(request):
    return request.param


def line(ts, message, **extra):
    return json.dumps(
        {"ts": ts, "severity": "INFO", "logger": "fleet_worker", "message": message, **extra}
    )


LINES = [
    line("2026-12-01T10:00:00.000+00:00", "worker started: Config(...) prompt_versions=pass1-v2"),
    line("2026-12-01T10:00:01.000+00:00", "job leased", job_id="j1"),
    line("2026-12-01T10:00:10.800+00:00", "job completed", job_id="j1", status="ran"),
    line("2026-12-01T10:00:11.000+00:00", "job leased", job_id="j2"),
    line(
        "2026-12-01T10:00:12.000+00:00", "job failed: bad_output", job_id="j2", status="bad_output"
    ),
    "not json",
    line(
        "2026-12-01T10:00:13.000+00:00",
        "job completed from a stored result",
        job_id="j3",
        status="cached",
    ),
    line("2026-12-01T10:00:14.000+00:00", "received signal 2: stopping after the current job"),
]
SHOWN = [
    "Connected. Waiting for work (Ctrl+C to stop).",
    None,
    "\u2713 shot done in 9.8 s (12 today)",
    None,
    "\u2717 shot failed: bad_output",
    None,
    "\u2713 shot done (13 today)",
    "Finishing the shot in hand. Press Ctrl+C again to stop now.",
]
FORMAT = (
    "$s = New-JobLineState -DoneToday 11; $out = @(); "
    "foreach ($l in [IO.File]::ReadAllLines($env:LINES)) { $out += ,(Format-JobLine -Line $l -State $s) }; "
    "ConvertTo-Json -InputObject $out -Compress"
)


@needs_ps
def test_one_human_line_per_job(shell, tmp_path):
    path = tmp_path / "lines.log"
    path.write_text("\n".join(LINES), encoding="utf-8")
    assert ps(shell, FORMAT, LINES=str(path)) == SHOWN


@needs_ps
def test_format_job_line_ignores_the_locale(shell, tmp_path):
    path = tmp_path / "lines.log"
    path.write_text("\n".join(LINES[1:3]), encoding="utf-8")
    german = "[System.Globalization.CultureInfo]::CurrentCulture = [System.Globalization.CultureInfo]::GetCultureInfo('de-DE'); "
    assert ps(shell, german + FORMAT, LINES=str(path))[1] == "\u2713 shot done in 9.8 s (12 today)"


@needs_ps
def test_todays_count_comes_from_todays_log(shell, tmp_path):
    path = tmp_path / "worker.log"
    path.write_text("\n".join(LINES), encoding="utf-8")
    assert ps(shell, "Get-DoneToday -Path $env:P", P=str(path)) == 2
    assert ps(shell, "Get-DoneToday -Path $env:P", P=str(tmp_path / "none.log")) == 0


@needs_ps
def test_worker_output_is_logged_whole_and_shown_short(shell, tmp_path):
    path = tmp_path / "lines.log"
    path.write_text("\n".join(LINES[1:3]), encoding="utf-8")
    script = (
        "$p = [pscustomobject]@{ StandardOutput = [IO.File]::OpenText($env:LINES) }; $log = New-Object IO.StringWriter; "
        "Read-WorkerOutput -Process $p -State (New-JobLineState) -Log $log; $p.StandardOutput.Dispose(); "
        "[Console]::WriteLine('---'); [Console]::Write($log.ToString())"
    )
    proc = run_ps(shell, script, LINES=str(path))
    assert proc.returncode == 0, proc.stderr
    shown, _, logged = proc.stdout.partition("---")
    assert "\u2713 shot done in 9.8 s (1 today)" in shown
    assert logged.split() == [w for l in LINES[1:3] for w in l.split()]  # every line, unchanged


@needs_ps
@pytest.mark.parametrize(
    ("code", "words"),
    [
        (0, "Start it again"),
        (3, "something is wrong"),
        (4, "no longer valid"),
        (130, "back to the queue"),
        (1, "log"),
    ],
)
def test_exit_messages(shell, code, words):
    message = ps(shell, f"Get-ExitMessage -Code {code} -LogPath 'C:/x/worker.log' | ConvertTo-Json")
    assert words in message


@needs_ps
@pytest.mark.parametrize(
    ("answer", "ok"),
    [
        (None, True),
        ({"models": []}, True),
        ({"models": [{"name": "llama3:8b", "size": 5, "size_vram": 5}]}, False),
    ],
)
def test_another_ollama_with_a_model_loaded_is_refused(shell, tmp_path, answer, ok):
    path = tmp_path / "ps.json"
    path.write_text(json.dumps(answer), encoding="utf-8")
    script = "$a = [IO.File]::ReadAllText($env:P) | ConvertFrom-Json; (Get-OllamaBusyVerdict -Ps $a).Ok | ConvertTo-Json"
    assert ps(shell, script, P=str(path)) is ok


@needs_ps
@pytest.mark.parametrize(
    ("models", "ok"),
    [
        ([{"name": "qwen3-vl:8b-instruct", "size": 100, "size_vram": 100}], True),
        ([{"name": "qwen3-vl:8b-instruct", "size": 100, "size_vram": 60}], False),  # 40% on the CPU
        ([{"name": "other", "size": 100, "size_vram": 100}], False),
        ([], False),
    ],
)
def test_the_whole_model_must_be_on_the_gpu(shell, tmp_path, models, ok):
    path = tmp_path / "ps.json"
    path.write_text(json.dumps({"models": models}), encoding="utf-8")
    script = "$a = [IO.File]::ReadAllText($env:P) | ConvertFrom-Json; (Get-OffloadVerdict -Ps $a -Model 'qwen3-vl:8b-instruct').Ok | ConvertTo-Json"
    assert ps(shell, script, P=str(path)) is ok


@needs_ps
def test_uninstall_deletes_only_the_marked_fleetworker_folder(shell, tmp_path):
    local = tmp_path / "Local"
    marked = local / "FleetWorker"
    marked.mkdir(parents=True)
    (marked / ".fleetworker").write_text("0.0.6", encoding="ascii")
    unmarked = tmp_path / "Other" / "FleetWorker"
    unmarked.mkdir(parents=True)
    cases = {
        "marked": (str(marked), str(local), True),
        "trailing separator": (str(marked) + "/", str(local), True),
        "no marker": (str(unmarked), str(tmp_path / "Other"), False),
        "the parent": (str(local), str(local), False),
        "empty LOCALAPPDATA": (str(marked), "", False),
        "relative LOCALAPPDATA": ("FleetWorker", ".", False),
    }
    path = tmp_path / "cases.json"
    path.write_text(json.dumps({k: v[:2] for k, v in cases.items()}), encoding="utf-8")
    script = (
        "$c = [IO.File]::ReadAllText($env:P) | ConvertFrom-Json; $out = [ordered]@{}; "
        "foreach ($p in $c.PSObject.Properties) { $out[$p.Name] = Test-UninstallTarget -Path $p.Value[0] -LocalAppData $p.Value[1] }; "
        "$out | ConvertTo-Json -Compress"
    )
    assert ps(shell, script, P=str(path)) == {k: v[2] for k, v in cases.items()}


def test_start_runs_ollama_on_loopback_in_its_own_hidden_console():
    assert "$ollamaHost = '127.0.0.1:11535'" in START and "$env:OLLAMA_HOST = $ollamaHost" in START
    serve = next(l for l in START.splitlines() if "Start-Process" in l and "serve" in l)
    assert "-WindowStyle Hidden" in serve  # its own console: Ctrl+C here must not stop it mid-shot
    assert "Stop-PrivateOllama -Root $root" in START


def test_start_passes_the_token_through_the_workers_environment_only():
    assert "$env:FLEET_WORKER_TOKEN" not in START
    assert "EnvironmentVariables['FLEET_WORKER_TOKEN'] = Unprotect-FleetToken" in START
    assert "EnvironmentVariables.Remove('FLEET_WORKER_TOKEN')" in START
    assert "EnvironmentVariables['FLEET_BROKER_URL'] = $pins.broker_url" in START
    assert "'-m fleet_worker.cli --idle-exit 20m --max-consecutive-failures 3'" in START
    assert "$runner = 'pass1'" in START


def test_uninstall_checks_the_target_before_deleting():
    assert UNINSTALL.index("Test-UninstallTarget") < UNINSTALL.index(
        "Remove-Item -LiteralPath $root"
    )
    assert "Stop-PrivateOllama -Root $root" in UNINSTALL and "Remove-FleetShortcuts" in UNINSTALL
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run -q --no-project --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_installer_run.py`
Expected: collection ERROR `FileNotFoundError: ... installer/windows/start.ps1`.

- [ ] **Step 3: Append the run-time functions to the module** (before `Export-ModuleMember`)

```powershell
function New-JobLineState {
    param([int]$DoneToday = 0)
    @{ Leased = @{}; DoneToday = $DoneToday }
}

function ConvertTo-LineTime {
    # pwsh 7's ConvertFrom-Json already made the ISO text a DateTime; 5.1 leaves it a string.
    param([AllowNull()][object]$Value)
    if ($Value -is [datetime]) { return [DateTimeOffset]$Value }
    if ($Value -is [string]) {
        $t = [DateTimeOffset]::MinValue
        if ([DateTimeOffset]::TryParse($Value, $script:Invariant, [System.Globalization.DateTimeStyles]::None, [ref]$t)) { return $t }
    }
    return $null
}

function Format-JobLine {
    <# One worker JSON log line in, one line for the contributor out, or $null for lines they need not see
       (spec section 3). $State carries the lease times by job id and the day's count between calls. #>
    param([Parameter(Mandatory)][AllowEmptyString()][string]$Line, [Parameter(Mandatory)][hashtable]$State)
    if (-not $Line.StartsWith('{')) { return $null }
    try { $o = $Line | ConvertFrom-Json -ErrorAction Stop } catch { return $null }
    $names = @($o.PSObject.Properties | ForEach-Object { $_.Name })
    if ($names -cnotcontains 'message') { return $null }
    $msg = [string]$o.message
    $id = ''
    if ($names -ccontains 'job_id') { $id = [string]$o.job_id }
    $at = $null
    if ($names -ccontains 'ts') { $at = ConvertTo-LineTime $o.ts }
    $done = [string][char]0x2713
    $failed = [string][char]0x2717
    if ($msg -ceq 'job leased') {
        if ($id -and $null -ne $at) { $State.Leased[$id] = $at }
        return $null
    }
    if ($msg -ceq 'job completed' -or $msg -ceq 'job completed from a stored result') {
        $State.DoneToday++
        $text = "$done shot done"
        if ($id -and $null -ne $at -and $State.Leased.ContainsKey($id)) {
            $text += ' in ' + ($at - $State.Leased[$id]).TotalSeconds.ToString('0.0', $script:Invariant) + ' s'
            $State.Leased.Remove($id)
        }
        return "$text ($($State.DoneToday) today)"
    }
    if ($msg.StartsWith('job failed: ')) {
        if ($id) { $State.Leased.Remove($id) }
        return "$failed shot failed: " + $msg.Substring(12)
    }
    if ($msg.StartsWith('job not completed') -or $msg.StartsWith('lease lost')) { return "$failed shot not finished; it goes back to the queue" }
    if ($msg.StartsWith('broker unavailable')) { return '! the fleet is not answering; retrying' }
    if ($msg.StartsWith('worker started')) { return 'Connected. Waiting for work (Ctrl+C to stop).' }
    if ($msg.StartsWith('received signal') -and $msg.EndsWith('stopping after the current job')) {
        return 'Finishing the shot in hand. Press Ctrl+C again to stop now.'
    }
    return $null
}

function Get-DoneToday {
    param([Parameter(Mandatory)][string]$Path)
    $state = New-JobLineState
    if (Test-Path -LiteralPath $Path) {
        foreach ($l in [System.IO.File]::ReadAllLines($Path)) { [void](Format-JobLine -Line $l -State $state) }
    }
    return $state.DoneToday
}

function Read-WorkerOutput {
    # Every line to the log, the short form to the window. [Console]::WriteLine, not Write-Host: after Ctrl+C this
    # runs in start.ps1's finally block, where cmdlet output to a stopping pipeline can throw.
    param([Parameter(Mandatory)][object]$Process, [Parameter(Mandatory)][hashtable]$State, [Parameter(Mandatory)][object]$Log)
    while ($true) {
        $l = $Process.StandardOutput.ReadLine()
        if ($null -eq $l) { return }
        $Log.WriteLine($l)
        $Log.Flush()
        $shown = Format-JobLine -Line $l -State $State
        if ($null -ne $shown) { [Console]::WriteLine($shown) }
    }
}

function Get-ExitMessage {
    param([Parameter(Mandatory)][int]$Code, [string]$LogPath)
    switch ($Code) {
        0 { return 'Stopped: no work for 20 minutes, or you pressed Ctrl+C. Start it again any time.' }
        3 { return "Stopped after 3 jobs in a row failed: something is wrong on this PC or in the fleet. Please send the maintainer this log: $LogPath" }
        4 { return 'This invite is no longer valid; ask for a new one.' }
        130 { return 'Stopped now. The unfinished shot goes back to the queue in about a minute.' }
        default { return "The worker stopped with an error (code $Code). Please send the maintainer this log: $LogPath" }
    }
}

function Get-OllamaJson {
    param([Parameter(Mandatory)][string]$Uri)
    try { return Invoke-RestMethod -Uri $Uri -TimeoutSec 3 -UseBasicParsing } catch { return $null }
}

function Wait-Ollama {
    param([Parameter(Mandatory)][string]$Uri, [int]$Seconds = 30)
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if ($null -ne (Get-OllamaJson -Uri $Uri)) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

function Get-OllamaBusyVerdict {
    # $Ps: GET http://127.0.0.1:11434/api/ps of the contributor's own Ollama, or $null when nothing answers.
    param([AllowNull()][object]$Ps)
    if ($null -eq $Ps) { return New-Verdict $true 'No other Ollama is running.' }
    $loaded = @($Ps.models | Where-Object { $null -ne $_ })
    if ($loaded.Count -eq 0) { return New-Verdict $true 'Another Ollama is running, idle; that is fine.' }
    $names = ($loaded | ForEach-Object { $_.name }) -join ', '
    New-Verdict $false "Another Ollama on this PC has a model loaded ($names) and would share the graphics memory. Quit it (taskbar), then start again."
}

function Get-OffloadVerdict {
    # After loading the model: is all of it on the graphics card? Any part on the CPU makes a shot several times
    # slower, and the leases would run out.
    param([Parameter(Mandatory)][object]$Ps, [Parameter(Mandatory)][string]$Model)
    $entry = @($Ps.models | Where-Object { $null -ne $_ -and [string]$_.name -ceq $Model }) | Select-Object -First 1
    if ($null -eq $entry) { return New-Verdict $false 'The model did not load. Start again; if it repeats, tell the maintainer.' }
    $size = ConvertTo-ByteCount $entry.size
    $vram = ConvertTo-ByteCount $entry.size_vram
    if ($size -le 0 -or $vram -lt $size) {
        $pct = 0
        if ($size -gt 0) { $pct = [math]::Floor(100 * $vram / $size) }
        return New-Verdict $false "Ollama put only $pct% of the model on the graphics card; the rest would run on the processor, too slowly for the fleet. Update the graphics driver, or tell the maintainer which card you have."
    }
    New-Verdict $true 'The model is on the graphics card.'
}

function Test-UninstallTarget {
    # Only <LOCALAPPDATA>\FleetWorker, and only when it holds the installer's marker file.
    param([AllowEmptyString()][string]$Path, [AllowEmptyString()][string]$LocalAppData)
    if (-not $LocalAppData -or -not [System.IO.Path]::IsPathRooted($LocalAppData)) { return $false }
    if (-not $Path -or -not [System.IO.Path]::IsPathRooted($Path)) { return $false }
    $separators = [char[]]@('\', '/')
    $expected = [System.IO.Path]::GetFullPath((Join-Path $LocalAppData 'FleetWorker')).TrimEnd($separators)
    $given = [System.IO.Path]::GetFullPath($Path).TrimEnd($separators)
    if (-not [string]::Equals($given, $expected, [System.StringComparison]::OrdinalIgnoreCase)) { return $false }
    return (Test-Path -LiteralPath (Join-Path $given '.fleetworker') -PathType Leaf)
}
```

- [ ] **Step 4: Write `start.ps1`**

```powershell
<#
"Fleet - contribute GPU" (ADR 0044; spec section 3). Starts the private Ollama on 127.0.0.1:11535, pulls the model
on the first run, runs the worker in this window with one line per job, and stops Ollama when the worker exits.
Ctrl+C once: finish the shot in hand, then exit. Twice, or closing the window: exit now.
#>
param([switch]$TestMode)  # Windows Sandbox test: the smoke runner and a tiny model on the CPU (docs/runbook.md)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Import-Module (Join-Path $PSScriptRoot 'FleetInstaller.psm1') -Force
$pins = Read-Pins -Path (Join-Path $PSScriptRoot 'pins.json')
$root = Join-Path $env:LOCALAPPDATA 'FleetWorker'
$ollamaHost = '127.0.0.1:11535'  # loopback only: nothing else on the network can reach it
$ollamaExe = Join-Path $root 'ollama\ollama.exe'
$model = $pins.model
$runner = 'pass1'
if ($TestMode) { $model = 'qwen3:0.6b'; $runner = 'smoke' }
$logPath = Join-Path $root ('logs\worker-' + (Get-Date -Format 'yyyy-MM-dd') + '.log')

$lock = Enter-FleetLock
if ($null -eq $lock) {
    [Console]::WriteLine('Fleet is already running in another window.')
    [void][Console]::ReadLine()
    exit 1
}
$script:ollama = $null
$script:worker = $null
$script:log = $null
$script:state = $null
$script:errors = $null

function Invoke-FleetSession {
    # Returns why the session ended early, or $null when the worker ran.
    $busy = Get-OllamaBusyVerdict -Ps (Get-OllamaJson -Uri 'http://127.0.0.1:11434/api/ps')
    if (-not $busy.Ok) { return $busy.Message }

    Get-ChildItem -LiteralPath (Join-Path $root 'logs') -Filter 'worker-*.log' |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-14) } | Remove-Item -Force
    Stop-PrivateOllama -Root $root  # one left behind by a closed window
    $env:OLLAMA_HOST = $ollamaHost
    $env:OLLAMA_MODELS = Join-Path $root 'models'
    # Its own hidden console: a Ctrl+C in this window reaches every process attached to it.
    $script:ollama = Start-Process -FilePath $ollamaExe -ArgumentList 'serve' -WindowStyle Hidden -PassThru -RedirectStandardError (Join-Path $root 'logs\ollama.log') -RedirectStandardOutput (Join-Path $root 'logs\ollama.out.log')
    if (-not (Wait-Ollama -Uri "http://$ollamaHost/api/version" -Seconds 30)) { return "Ollama did not start. Its log: $root\logs\ollama.log" }

    $tags = Get-OllamaJson -Uri "http://$ollamaHost/api/tags"
    $have = @($tags.models | Where-Object { $null -ne $_ -and [string]$_.name -ceq $model })
    if ($have.Count -eq 0) {
        Write-Host "Downloading the model $model (about 6 GB, first run only)..."
        # Start-Process, not &: this function's output is its return value, and pull's progress must reach the
        # window, not $message.
        $pull = Start-Process -FilePath $ollamaExe -ArgumentList 'pull', $model -NoNewWindow -Wait -PassThru
        if ($pull.ExitCode -ne 0) { return 'The model download did not finish. Start again to resume it.' }
    }
    if (-not $TestMode) {
        $body = @{ model = $model; keep_alive = '10m' } | ConvertTo-Json
        Invoke-RestMethod -Method Post -Uri "http://$ollamaHost/api/generate" -Body $body -ContentType 'application/json' -TimeoutSec 300 -UseBasicParsing | Out-Null
        $offload = Get-OffloadVerdict -Ps (Get-OllamaJson -Uri "http://$ollamaHost/api/ps") -Model $model
        if (-not $offload.Ok) { return $offload.Message }
    }

    $script:state = New-JobLineState -DoneToday (Get-DoneToday -Path $logPath)
    $script:log = New-Object System.IO.StreamWriter($logPath, $true)
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = Join-Path $root 'venv\Scripts\python.exe'
    $psi.Arguments = '-m fleet_worker.cli --idle-exit 20m --max-consecutive-failures 3'
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $psi.WorkingDirectory = $root
    foreach ($k in @($psi.EnvironmentVariables.Keys)) {
        if ($k -like 'FLEET_*' -or $k -like 'OTEL_*') { $psi.EnvironmentVariables.Remove($k) }  # no telemetry, no stray settings
    }
    $psi.EnvironmentVariables['FLEET_BROKER_URL'] = $pins.broker_url
    $psi.EnvironmentVariables['FLEET_RESULTS_HOST'] = $pins.results_host
    $psi.EnvironmentVariables['FLEET_RUNNER'] = $runner
    $psi.EnvironmentVariables['FLEET_MODEL_URL'] = "http://$ollamaHost"
    $psi.EnvironmentVariables['FLEET_MODEL'] = $model
    $psi.EnvironmentVariables['FLEET_RESULTS_DIR'] = Join-Path $root 'results'
    $psi.EnvironmentVariables['PYTHONUNBUFFERED'] = '1'
    $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    # The token: decrypted into the worker's environment only, never a file, a command line or this window's
    # environment (which Ollama inherits).
    $psi.EnvironmentVariables['FLEET_WORKER_TOKEN'] = Unprotect-FleetToken -Path (Join-Path $root 'token.dpapi')
    $script:worker = [System.Diagnostics.Process]::Start($psi)
    $psi.EnvironmentVariables.Remove('FLEET_WORKER_TOKEN')
    $script:errors = $script:worker.StandardError.ReadToEndAsync()  # in the background, or a full pipe stalls the worker
    Read-WorkerOutput -Process $script:worker -State $script:state -Log $script:log
    return $null
}

$message = $null
try {
    $message = Invoke-FleetSession
} catch {
    $message = "Something went wrong: $($_.Exception.Message) The logs are in $root\logs."
} finally {
    # Ctrl+C lands here too. The worker got the same Ctrl+C and is finishing its shot: keep showing its lines.
    if ($null -ne $script:worker) {
        Read-WorkerOutput -Process $script:worker -State $script:state -Log $script:log
        $script:worker.WaitForExit()
        $message = Get-ExitMessage -Code $script:worker.ExitCode -LogPath $logPath
    }
    if ($null -ne $script:log) {
        if ($null -ne $script:errors) { $script:log.Write($script:errors.Result) }
        $script:log.Dispose()
    }
    if ($null -ne $script:ollama -and -not $script:ollama.HasExited) { Stop-Process -Id $script:ollama.Id -Force -ErrorAction SilentlyContinue }
    Stop-PrivateOllama -Root $root  # its runner processes too: frees the graphics memory
    $lock.ReleaseMutex()
    $lock.Dispose()
    if (-not $message) { $message = 'Stopped.' }
    [Console]::WriteLine('')
    [Console]::WriteLine($message)
    [Console]::WriteLine('Press Enter to close.')
    [void][Console]::ReadLine()
}
```

- [ ] **Step 5: Write `uninstall.ps1`**

```powershell
<#
"Fleet - uninstall" (ADR 0044; spec section 3). Deletes %LOCALAPPDATA%\FleetWorker (Ollama, the model, Python, the
worker, logs and the token) and the Start menu shortcuts. The registry entry stays live until the maintainer
revokes it, so tell them.
#>
param([switch]$Yes)  # no question asked (Windows Sandbox test)
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'FleetInstaller.psm1') -Force
$root = Join-Path $env:LOCALAPPDATA 'FleetWorker'

function Stop-Uninstall([string]$Message) {
    Write-Host $Message
    [void](Read-Host 'Press Enter to close')
    exit 0
}

if (-not (Test-UninstallTarget -Path $root -LocalAppData $env:LOCALAPPDATA)) { Stop-Uninstall "Nothing to uninstall at $root." }
if (-not $Yes) {
    $answer = Read-Host 'Remove Fleet from this PC (about 9 GB: Ollama, the model, the worker, the logs and your invite token)? Type yes'
    if ($answer -ne 'yes') { Stop-Uninstall 'Nothing was removed.' }
}
$lock = Enter-FleetLock
if ($null -eq $lock) { Stop-Uninstall 'Close the Fleet window first (Ctrl+C), then uninstall again.' }
try {
    Stop-PrivateOllama -Root $root
    Set-Location -LiteralPath $env:TEMP  # Windows cannot delete a folder a console is in
    Remove-FleetShortcuts
    Remove-Item -LiteralPath $root -Recurse -Force
} finally {
    $lock.ReleaseMutex()
    $lock.Dispose()
}
Stop-Uninstall 'Fleet is removed. Please tell the maintainer, so your invite can be switched off too.'
```

`$answer -ne 'yes'` is a deliberate case-insensitive compare, so "Yes" also works. The `FORBIDDEN` `-eq` heuristic matches only `-eq`, not `-ne`. If a linter flags this line anyway, keep it and add the comment `# case-insensitive on purpose: Yes, YES`.

- [ ] **Step 6: Run the installer tests**

Run: `uv run -q --no-project --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_installer_run.py scripts/tests/test_installer_install.py scripts/tests/test_installer_checks.py`
Expected: all pass under each installed shell.

- [ ] **Step 7: Mutation check of the uninstall guard, by hand**

`scripts/mutate.py` runs a Python package's tests, so do this one by hand. In `Test-UninstallTarget`, replace the last line `return (Test-Path -LiteralPath (Join-Path $given '.fleetworker') -PathType Leaf)` with `return $true`. Then run `uv run -q --no-project --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_installer_run.py -k uninstall`.
Expected: FAIL on `no marker`. Restore with `git checkout -- installer/windows/FleetInstaller.psm1` and rerun to see it pass.

- [ ] **Step 8: Commit**

```bash
git add installer/windows scripts/tests/test_installer_run.py
git commit -q -F - <<'EOF'
feat(installer): start.ps1 and uninstall.ps1 (ADR 0044)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 11: The release step: `scripts/build-installer.ps1`

**Where the release hashes get written: a script the maintainer runs, not `release-worker.yml`.** There are three reasons:
1. The zip carries the broker's URL and the bucket host. This public repo publishes neither, and a release asset is public. `docs/security.md` accepts that anyone with the URL can trip the flood kill switch, so the URL goes out privately with the invite.
2. The wheel's SHA-256 exists only after the release job built it, so the tag's own files cannot contain it without a second commit. A build after the release solves that. It also runs `gh attestation verify` on the published wheel, as the Colab runbook does (docs/runbook.md "A Colab run", step 1).
3. `release-worker.yml` stays as reviewed (ADR 0030): no new CI write path and no `.github/` change.

The cost is one tested command per release. The uv and Ollama hashes are committed in `pins.json` and change only by PR. `notebooks/requirements-colab.txt` from the tag is bundled as `requirements.txt`. It is already a universal export: `worker/uv.lock` has `av-18.1.1-cp311-abi3-win_amd64.whl`. A separate `requirements-windows.txt` would be a byte-identical copy that drifts.

**Files:**
- Create: `scripts/build-installer.ps1`
- Create: `scripts/tests/test_build_installer.py`

**Interfaces:**
- Consumes: `Test-BrokerUrl`, `Read-Pins`, `Test-ReleasePins` (Tasks 8-9); `gh repo view`, `gh release download`, `gh attestation verify`; `git archive`.
- Produces: `./scripts/build-installer.ps1 -Version X.Y.Z -BrokerUrl https://<host> -ResultsHost <host> [-OutDir <dir>]`. It writes `<OutDir>/fleet-installer-X.Y.Z.zip` (default `dist/`, git-ignored) containing `install.cmd`, `install.ps1`, `start.ps1`, `uninstall.ps1`, `FleetInstaller.psm1`, the filled `pins.json`, `requirements.txt` and `fleet_worker-X.Y.Z-py3-none-any.whl`. Its last stdout line is `<sha256>  fleet-installer-X.Y.Z.zip`.

- [ ] **Step 1: Write the failing tests**

Create `scripts/tests/test_build_installer.py`:

```python
"""scripts/build-installer.ps1 (ADR 0044): the zip for one worker-v* release, with the verified wheel's hash and
the broker URL written into pins.json. gh and git are stand-ins here."""

import hashlib
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "build-installer.ps1"
PWSH = shutil.which("pwsh")  # a maintainer tool: pwsh 7 only
BROKER = "https://fleet-broker-abc123-uc.a.run.app"
WHEEL = "fleet_worker-0.0.6-py3-none-any.whl"

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh is not installed")

STAND_INS = r"""
function gh {
  $global:LASTEXITCODE = 0
  if ($args[0] -eq 'repo') { 'owner/repo'; return }
  if ($args[0] -eq 'release') {
    $i = [array]::IndexOf($args, '-D'); $d = $args[$i + 1]
    New-Item -ItemType Directory -Force -Path $d | Out-Null
    Copy-Item -LiteralPath $env:FAKE_WHEEL -Destination $d
    Copy-Item -LiteralPath ($env:FAKE_WHEEL + '.sha256') -Destination $d
    Set-Content -LiteralPath $env:FAKE_CALLED -Value 'yes'
    return
  }
  if ($args[0] -eq 'attestation') { $global:LASTEXITCODE = [int]$env:FAKE_ATTEST_EXIT; return }
}
function git {
  $global:LASTEXITCODE = 0
  $i = [array]::IndexOf($args, '-o'); Copy-Item -LiteralPath $env:FAKE_SRC_ZIP -Destination $args[$i + 1]
}
"""


def build(tmp_path, *, broker=BROKER, attest_exit=0, sha_file=None):
    wheel = tmp_path / "rel" / WHEEL
    wheel.parent.mkdir()
    wheel.write_bytes(b"not really a wheel")
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    (tmp_path / "rel" / (WHEEL + ".sha256")).write_text(
        f"{sha_file or digest}  {WHEEL}\n", encoding="ascii"
    )
    src = tmp_path / "src.zip"
    with zipfile.ZipFile(src, "w") as z:
        for f in (ROOT / "installer" / "windows").iterdir():
            z.write(f, f"installer/windows/{f.name}")
        z.write(ROOT / "notebooks" / "requirements-colab.txt", "notebooks/requirements-colab.txt")
    stand_ins = tmp_path / "stand-ins.ps1"
    stand_ins.write_text(STAND_INS, encoding="utf-8")
    out = tmp_path / "out"
    env = {
        **os.environ,
        "FAKE_WHEEL": str(wheel),
        "FAKE_SRC_ZIP": str(src),
        "FAKE_ATTEST_EXIT": str(attest_exit),
        "FAKE_CALLED": str(tmp_path / "called"),
    }
    proc = subprocess.run(
        [
            PWSH,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f". '{stand_ins}'; & '{SCRIPT}' -Version 0.0.6 -BrokerUrl {broker} -ResultsHost bucket.s3.amazonaws.com -OutDir '{out}'",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    return proc, out / "fleet-installer-0.0.6.zip", digest


def test_builds_a_zip_with_the_release_values_filled_in(tmp_path):
    proc, zip_path, digest = build(tmp_path)
    assert proc.returncode == 0, proc.stderr
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())
        pins = json.loads(z.read("pins.json"))
    assert {
        "install.cmd",
        "install.ps1",
        "start.ps1",
        "uninstall.ps1",
        "FleetInstaller.psm1",
        "pins.json",
        "requirements.txt",
        WHEEL,
    } <= names
    assert pins["version"] == "0.0.6" and pins["broker_url"] == BROKER
    assert pins["results_host"] == "bucket.s3.amazonaws.com"
    assert pins["wheel"] == {"file": WHEEL, "sha256": digest}
    last = proc.stdout.strip().splitlines()[-1]
    assert last == f"{hashlib.sha256(zip_path.read_bytes()).hexdigest()}  {zip_path.name}"


def test_a_failed_attestation_ships_nothing(tmp_path):
    proc, zip_path, _ = build(tmp_path, attest_exit=1)
    assert proc.returncode != 0 and not zip_path.exists()


def test_a_wheel_that_differs_from_its_sha256_file_ships_nothing(tmp_path):
    proc, zip_path, _ = build(tmp_path, sha_file="0" * 64)
    assert proc.returncode != 0 and not zip_path.exists()


def test_a_bad_broker_url_is_refused_before_downloading(tmp_path):
    proc, zip_path, _ = build(tmp_path, broker=BROKER + "/")
    assert proc.returncode != 0 and not zip_path.exists()
    assert not (tmp_path / "called").exists()
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run -q --no-project --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_build_installer.py`
Expected: FAIL. The script does not exist, so pwsh exits non-zero and `zipfile` raises `FileNotFoundError`.

- [ ] **Step 3: Write the script**

```powershell
<#
Builds the contributor installer zip for one worker release (ADR 0044; docs/runbook.md "Adding a contributor").

  ./scripts/build-installer.ps1 -Version 0.0.6 -BrokerUrl https://<broker host> -ResultsHost <bucket>.s3.amazonaws.com

1. Downloads the worker-v<Version> release wheel and its .sha256, checks the wheel with gh attestation verify
   (built by release-worker.yml from that tag on main, ADR 0030) and against the .sha256 file.
2. Takes installer/windows and notebooks/requirements-colab.txt from the tag itself (git archive), so the zip
   installs exactly that release.
3. Writes the version, the broker URL, the results host and the wheel's name and SHA-256 into pins.json (uv and
   Ollama are pinned in the committed file), refuses if anything is still unpinned, zips it all into
   <OutDir>/fleet-installer-<Version>.zip and prints the zip's SHA-256.
The zip carries the broker's URL, which this public repository does not publish: send it privately, like the invite.
#>
param(
  [Parameter(Mandatory)][string]$Version,
  [Parameter(Mandatory)][string]$BrokerUrl,
  [Parameter(Mandatory)][string]$ResultsHost,
  [string]$OutDir = (Join-Path (Split-Path -Parent $PSScriptRoot) 'dist')
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
Import-Module (Join-Path $repoRoot 'installer/windows/FleetInstaller.psm1') -Force

if ($Version -cnotmatch '^\d+\.\d+\.\d+\z') { throw '-Version must look like 0.0.6' }
if (-not (Test-BrokerUrl $BrokerUrl)) { throw '-BrokerUrl must be https://<host> in lower case, with no port, path or trailing slash (the invites carry the same string)' }
if ($ResultsHost -cnotmatch '^[a-z0-9]([a-z0-9.-]*[a-z0-9])?\z') { throw '-ResultsHost must be a bare host name' }
$tag = "worker-v$Version"
$wheelName = "fleet_worker-$Version-py3-none-any.whl"
$out = Join-Path $OutDir "fleet-installer-$Version.zip"
if (Test-Path -LiteralPath $out) { throw "$out exists; delete it first" }

$work = Join-Path ([IO.Path]::GetTempPath()) ('fleet-installer-' + [guid]::NewGuid().ToString('n'))
New-Item -ItemType Directory -Path $work | Out-Null
try {
  $repo = gh repo view --json nameWithOwner -q .nameWithOwner
  if ($LASTEXITCODE -ne 0) { throw 'gh repo view failed (gh auth login?)' }
  $release = Join-Path $work 'release'
  gh release download $tag -R $repo -p '*.whl' -p '*.whl.sha256' -D $release
  if ($LASTEXITCODE -ne 0) { throw "gh release download $tag failed" }
  $wheel = Join-Path $release $wheelName
  if (-not (Test-Path -LiteralPath $wheel)) { throw "$tag has no $wheelName" }
  gh attestation verify $wheel -R $repo
  if ($LASTEXITCODE -ne 0) { throw "gh attestation verify refused $wheelName: do not ship it" }
  $sha = (Get-FileHash -LiteralPath $wheel -Algorithm SHA256).Hash.ToLowerInvariant()
  $listed = ((Get-Content -LiteralPath "$wheel.sha256" -Raw).Trim() -split '\s+')[0]
  if ($sha -cne $listed) { throw "$wheelName differs from its .sha256 file" }

  $src = Join-Path $work 'src.zip'
  git -C $repoRoot archive --format=zip -o $src $tag installer/windows notebooks/requirements-colab.txt
  if ($LASTEXITCODE -ne 0) { throw "git archive $tag failed (git fetch --tags first?)" }
  $tree = Join-Path $work 'tree'
  Expand-Archive -LiteralPath $src -DestinationPath $tree
  $stage = Join-Path $work 'stage'
  Copy-Item -LiteralPath (Join-Path $tree 'installer/windows') -Destination $stage -Recurse
  Copy-Item -LiteralPath (Join-Path $tree 'notebooks/requirements-colab.txt') -Destination (Join-Path $stage 'requirements.txt')
  Copy-Item -LiteralPath $wheel -Destination $stage

  $pinsPath = Join-Path $stage 'pins.json'
  $text = [IO.File]::ReadAllText($pinsPath)
  $values = [ordered]@{
    '__VERSION__' = $Version; '__BROKER_URL__' = $BrokerUrl; '__RESULTS_HOST__' = $ResultsHost
    '__WHEEL_FILE__' = $wheelName; '__WHEEL_SHA256__' = $sha
  }
  foreach ($k in $values.Keys) { $text = $text.Replace($k, $values[$k]) }  # every value matched a strict pattern above
  [IO.File]::WriteAllText($pinsPath, $text, (New-Object System.Text.UTF8Encoding $false))
  $notReady = @(Test-ReleasePins -Pins (Read-Pins -Path $pinsPath))
  if ($notReady.Count -gt 0) { throw "pins.json is not ready: $($notReady -join ', ')" }

  New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
  Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $out
  "$((Get-FileHash -LiteralPath $out -Algorithm SHA256).Hash.ToLowerInvariant())  $(Split-Path -Leaf $out)"
} finally {
  Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
```

This script runs on the maintainer's pwsh 7, not on a contributor's PC, so `Get-FileHash` is fine here.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run -q --no-project --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_build_installer.py`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/build-installer.ps1 scripts/tests/test_build_installer.py
git commit -q -F - <<'EOF'
feat(scripts): build-installer.ps1 makes the contributor zip for one worker release (ADR 0044)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 12: Docs, the full suite, and the PR

**Files:**
- Create: `docs/adr/0044-contributor-mode.md`
- Modify: `docs/adr/README.md` (index row), `docs/decisions.md` (Security section, after the Q167 entry at line 130), `docs/runbook.md` (two sections after "Revoking a worker token", at line 65), `docs/security.md:111-115`

**Interfaces:**
- Consumes: everything above.
- Produces: the PR, held for the maintainer.

- [ ] **Step 1: Write ADR 0044**

Create `docs/adr/0044-contributor-mode.md`:

```markdown
# 0044. Contributor mode: invites, a Windows installer, per-token limits

**Status:** Proposed (decision Q168)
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
- On Windows, a second Ctrl+C takes effect when the model request in flight returns (Python delivers signals to
  the main thread between instructions).
- One manual, tested command per release. The zip goes out privately with the invite.
- A forwarded invite exposes one `open`-only token, capped at one lease, visible by name in `leased_by`/`done_by`.

## Alternatives considered
- A tray app or run-when-idle (more code than a console window, for a small circle); an unsigned `.exe`
  (SmartScreen; signing costs money); instructions only (too many steps to get right).
- Using the contributor's own Ollama (version and model drift, a shared GPU), or requiring it beforehand.
- Pasting a token (it ends up in shells and chats), or pre-minted slots (tokens nobody owns).
- Counting leases in Python (two broker instances race); a cap with no lock (READ COMMITTED lets two concurrent
  claims through).
- Building the zip in `release-worker.yml` (it publishes the URL, and the wheel's hash is not known yet); a
  separate `requirements-windows.txt` (a byte-identical copy of the universal `requirements-colab.txt`).
```

- [ ] **Step 2: Index and decisions**

Append to the table in `docs/adr/README.md`:

```markdown
| [0044](0044-contributor-mode.md) | Contributor mode: invite files, a Windows PowerShell installer with a private pinned Ollama, `max_leases` and buckets per token, a failure breaker in the worker; quarantine deferred with triggers | Proposed (Q168) |
```

In `docs/decisions.md`, after the Q167 entry (line 130-131), add:

```markdown
- **How does someone outside the maintainer's machines contribute a GPU?** Chosen: a small trusted circle, `open`
  jobs only. An invite file holds an `open`-only token capped at one lease (`max_leases`, counted in the claim's
  SQL under a per-token lock). A Windows PowerShell installer adds a private, hash-pinned Ollama on loopback.
  Each token gets its own rate buckets, and the worker stops after 3 failed jobs in a row. The maintainer builds
  the zip after each release and sends it privately, because it carries the broker URL. Quarantine and
  second-worker agreement wait for explicit triggers. Rejected: a tray app, an unsigned `.exe`, the contributor's
  own Ollama, pasted tokens, building the zip in CI (Q168). [0044](adr/0044-contributor-mode.md)
```

- [ ] **Step 3: Runbook sections**

In `docs/runbook.md`, after "Revoking a worker token" (line 65), add:

```markdown
## Adding a contributor

**When.** Someone in the trusted circle offers a Windows 10/11 PC with an NVIDIA or AMD GPU of 8 GB or more
([ADR 0044](adr/0044-contributor-mode.md)). Only `open` work goes to them (Q150).

**Steps.**
1. The broker must run the ADR 0044 image or later: an older one refuses a registry with `max_leases` and stops.
2. Make the invite: `./scripts/new-invite.ps1 -Name <name> -BrokerUrl <broker URL> -OutFile ./<name>.fleetinvite`.
   It prints the registry entry with `"max_leases": 1`; the token is in the vault as `FLEET_WORKER_TOKEN_<NAME>`.
3. Add the entry to the registry JSON and roll: steps 2-3 of "Revoking a worker token" (several invites per roll).
4. Once per worker release, build the installer: `./scripts/build-installer.ps1 -Version <x.y.z> -BrokerUrl <broker
   URL> -ResultsHost <bucket>.s3.amazonaws.com` (needs `gh auth login`); it prints the zip's SHA-256.
5. Send the zip and the invite privately (not a shared channel), with the zip's SHA-256; delete your copy of the
   invite. Tell them: unzip, put the invite next to `install.cmd`, double-click it (Windows asks to confirm a
   downloaded file); about 8 GB is downloaded on the first run; "Fleet - contribute GPU" in the Start menu; Ctrl+C
   to stop.
6. Have `open` work queued (the Sintel shots, CC-BY) and watch it with `fleet-progress <batch> --watch`.

**Expected.** Their name appears in the batch's worker list holding at most one job at a time. After 20 minutes
without work their window says it stopped.

## Revoking a contributor

**When.** They leave, their invite was forwarded or leaked, or their results look wrong.

**Steps.**
1. Delete their entry and roll: "Revoking a worker token" above. Then `Remove-Secret -Vault fleet -Name FLEET_WORKER_TOKEN_<NAME>`.
2. If their results look wrong: list their jobs with `fleet-timeline <batch>` (the bars are per worker) and requeue
   them for a trusted worker (`fleet-enqueue --requeue JOB_ID`). There is no quarantine yet (ADR 0044): if this
   happens, the quarantine work starts (spec section 6).

**Expected.** Within seconds of the new revision serving, their worker exits with status 4 and their window says
"This invite is no longer valid; ask for a new one." Uninstalling does not revoke: the entry stays live until
removed.
```

- [ ] **Step 4: The quarantine item in docs/security.md**

Replace the two remaining "Before phase 10" items (result integrity, first-stored-wins) with:

```markdown
- [ ] Result integrity (the key itself is done, ADR 0023): contributor results go to a quarantine prefix and are
      promoted after a check or a second worker's agreement. **Deferred for the trusted circle (ADR 0044).** Any one
      trigger in section 6 of the [contributor installer spec](superpowers/specs/2026-12-01-contributor-installer-design.md)
      starts this work first: a contributor the maintainer cannot reach, open results published unread, more than
      about 5 contributors or any running unattended for days, or a class beyond `open` going to contributors.
- [ ] First-stored-wins makes a poisoned result permanent (ADR 0025): needs an admin path to quarantine or delete a
      result object and reset its job. Deferred with the item above; `done_by` already records the writer.
```

- [ ] **Step 5: The full suite and the private-info check**

Run: `bash scripts/check.sh`
Expected: every stage `ok`, including pre-commit (the private-pattern check) and all tests. Read the summary line of each stage. `set -o pipefail` is in the script.

Run: `git grep -n -I -E "run\.app|amazonaws\.com" -- installer scripts/new-invite.ps1 scripts/build-installer.ps1 docs/adr/0044-contributor-mode.md`
Expected: only the made-up `fleet-broker-abc123-uc.a.run.app` and `bucket.s3.amazonaws.com` in tests, and `<bucket>.s3.amazonaws.com` in docs. No real hostname.

- [ ] **Step 6: Independent review**

Run the `security-reviewer` agent on `git diff main...HEAD`. The installer handles tokens, and nothing here touches IAM, Terraform, Docker, Kubernetes or `.github/`, so `infra-reviewer` is not required. Fix what it finds, with a test for each behaviour change.

- [ ] **Step 7: Commit and ship, held for the maintainer**

```bash
git add docs/adr/0044-contributor-mode.md docs/adr/README.md docs/decisions.md docs/runbook.md docs/security.md
git commit -q -F - <<'EOF'
docs: ADR 0044 contributor mode, runbook and security items (Q168)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
scripts/ship-pr.sh --hold "feat: contributor mode, installer and per-token limits (ADR 0044)" "$(cat <<'EOF'
Phase 10 contributor mode (spec and plan in docs/superpowers). Broker: per-token max_leases and rate buckets.
Worker 0.0.6: failure breaker, Windows stop signals, exit 4 on a refused token. Installer for Windows
PowerShell 5.1 with every download pinned; build-installer.ps1 for the release zip. ADR 0044 is Proposed.

Deploy order: broker first, then a registry with max_leases (an older broker refuses the key).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
EOF
)"
```

Expected: the PR is open, CI green, not merged (`--hold`).

---

### Task 13 (manual, maintainer): Deploy the broker

Only after the maintainer approves the PR and ADR 0044. Until this is done, no registry may carry `max_leases`.

- [ ] **Step 1:** Merge the PR. Build and push the broker image with a unique tag, then read its digest (infra/gcp/fleet/README.md, step 7).
- [ ] **Step 2:** `$env:TF_VAR_broker_image = "<repo>/broker@sha256:<digest>"`, then `scripts/tf-fleet.ps1 plan "-out=tfplan"`.
Expected: only the Cloud Run service's image changes.
- [ ] **Step 3:** Run the `infra-reviewer` agent on the plan in the foreground. The maintainer reviews it, then `scripts/tf-fleet.ps1 apply tfplan`.
- [ ] **Step 4:** Smoke test (README step 9): `/health` 204. A lease with the `pc` token answers 204 or 200 as before.

### Task 14 (manual, maintainer): Release 0.0.6, build the installer, roll the registry

- [ ] **Step 1:** Push the tag `worker-v0.0.6` on the merged main commit. `release-worker.yml` publishes the wheel, its `.sha256` and the attestation.
- [ ] **Step 2:** `git fetch --tags`, then `./scripts/build-installer.ps1 -Version 0.0.6 -BrokerUrl <broker URL> -ResultsHost <bucket>.s3.amazonaws.com`.
Expected: `dist/fleet-installer-0.0.6.zip` and its SHA-256.
- [ ] **Step 3:** Make two invites. `sandbox-test` is for Task 16; `<maintainer>-contrib` is for Task 15:
`./scripts/new-invite.ps1 -Name sandbox-test -BrokerUrl <url> -OutFile dist/sandbox/sandbox-test.fleetinvite`, and the same for the second one.
- [ ] **Step 4:** Add both printed entries to the registry JSON in one version and roll ("Revoking a worker token", steps 2-3).
Expected: the broker starts. A 401 storm or a failed revision means a bad entry, so roll back the registry version.

### Task 15 (manual, maintainer): Real GPU run as a test contributor

- [ ] **Step 1:** On the PC (RX 9070), unzip the installer to a new folder, put the `<maintainer>-contrib` invite next to `install.cmd`, and run it.
Expected: the GPU line names the RX 9070 with about 16 GB, the ROCm part downloads, and the invite file is gone.
- [ ] **Step 2:** Stop the maintainer's own Ollama (or leave it idle), enqueue the Sintel shots as an `open` batch (`fleet-enqueue --files ... --model qwen3-vl:8b-instruct --prompt-version pass1-v2 --data-class open --batch sintel-contrib --scene sintel-01 --upload-inputs <bucket>`), then start "Fleet - contribute GPU".
Expected: the model pull runs once, then "Connected" and one check-mark line per shot with a time. `fleet-progress sintel-contrib` shows `<maintainer>-contrib` holding at most one job.
- [ ] **Step 3:** Ctrl+C once during a shot.
Expected: the shot finishes, the window says "Stopped", and `Get-Process ollama` shows only the maintainer's own Ollama, if any.
- [ ] **Step 4:** Record the times (install, first pull, mean seconds per shot) for the learning log.

### Task 16 (manual, last): Windows Sandbox end-to-end

**Files:**
- Create: `installer/sandbox/fleet-e2e.wsb.template`
- Modify: `docs/runbook.md` (new section "Testing the installer in Windows Sandbox"), `docs/learning-log.md`
- Test: `scripts/tests/test_installer_install.py` (one test for the template)

- [ ] **Step 1: Write the failing test** (append to `test_installer_install.py`)

```python
def test_the_sandbox_template_has_no_gpu_networking_on_and_no_real_path():
    import xml.etree.ElementTree as ET

    text = (ROOT / "installer/sandbox/fleet-e2e.wsb.template").read_text(encoding="ascii")
    cfg = ET.fromstring(text)
    assert cfg.findtext("VGpu") == "Disable" and cfg.findtext("Networking") == "Enable"
    assert cfg.findtext("MappedFolders/MappedFolder/HostFolder") == "__INSTALLER_DIR__"
    assert ":\\" not in text  # no absolute path; the maintainer's is filled in at run time
```

Run: `uv run -q --no-project --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests/test_installer_install.py -k sandbox`
Expected: FAIL with `FileNotFoundError`.

- [ ] **Step 2: Write the template**

`installer/sandbox/fleet-e2e.wsb.template`:

```xml
<Configuration>
  <VGpu>Disable</VGpu>
  <Networking>Enable</Networking>
  <MemoryInMB>8192</MemoryInMB>
  <MappedFolders>
    <MappedFolder>
      <HostFolder>__INSTALLER_DIR__</HostFolder>
      <ReadOnly>false</ReadOnly>
    </MappedFolder>
  </MappedFolders>
</Configuration>
```

Without `SandboxFolder`, the folder appears on the sandbox user's desktop. `ReadOnly` is false so the installer can delete the invite.

Run the test again. Expected: PASS.

- [ ] **Step 3: Add the checklist to the runbook** (section "Testing the installer in Windows Sandbox"), then run it:

1. Once, as admin: `Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`, then reboot.
2. Unzip `dist/fleet-installer-0.0.6.zip` into `dist/sandbox/` next to `sandbox-test.fleetinvite`. Enqueue one demo job: `fleet-enqueue --demo 1 --prompt-version smoke-v1 --model qwen3:0.6b --data-class open --batch sandbox-e2e --upload-inputs <bucket>`.
3. `(Get-Content installer/sandbox/fleet-e2e.wsb.template -Raw).Replace('__INSTALLER_DIR__', (Resolve-Path dist/sandbox).Path) | Set-Content dist/fleet-e2e.wsb`, then open `dist/fleet-e2e.wsb`.
4. In the sandbox, in a PowerShell window: `powershell -ExecutionPolicy Bypass -File "$HOME\Desktop\sandbox\install.ps1" -TestMode`.
   Check: no GPU check; uv, Python, the worker and Ollama install; the invite file is gone; `token.dpapi` does not contain the token; both Start menu shortcuts exist.
5. `powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\FleetWorker\app\start.ps1" -TestMode`.
   Check: it pulls `qwen3:0.6b`, prints "Connected", then `✓ shot done in N s (1 today)`, and `fleet-progress sandbox-e2e` shows the job done by `sandbox-test`.
6. Ctrl+C once while idle. Check: "Stopped: ..." quickly, and `Get-Process ollama` finds nothing.
7. Enqueue 3 demo jobs, start, and press Ctrl+C twice during a job. Check: "Stopped now ...", and the job is leased again after 60 s.
8. Start, then close the window with X. Then `Get-Process ollama`: record whether the private Ollama stayed. Start again: it must clean up the leftover.
9. Enqueue 3 demo jobs *without* `--upload-inputs` (inputs missing), then start. Check: three failures, then "Stopped after 3 jobs in a row failed".
10. Remove `sandbox-test` from the registry and roll, then start. Check: "This invite is no longer valid; ask for a new one."
11. "Fleet - uninstall", type `yes`. Check: `%LOCALAPPDATA%\FleetWorker` and both shortcuts are gone.

- [ ] **Step 4: Record and ship**

Add "**Last drilled.** <date>, <passed/failed>, <what was found>" to the new runbook section and to "Adding a contributor". Append to `docs/learning-log.md`: what was built, what was learned, and the numbers (install time, download sizes, seconds per shot from Task 15). Fix any defect found test-first, then:

```bash
git switch -c docs/contributor-installer-drill main
git add installer/sandbox scripts/tests/test_installer_install.py docs/runbook.md docs/learning-log.md
git commit -q -F - <<'EOF'
docs: contributor installer sandbox drill and results (ADR 0044)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
scripts/ship-pr.sh "docs: contributor installer sandbox drill (ADR 0044)" "$(printf 'Windows Sandbox end-to-end of the contributor installer and the real-GPU run; results in the runbook and learning log.\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)')"
```

- [ ] **Step 5:** After both drills pass, invite one friend (runbook "Adding a contributor"). Then ask the phase's 3-4 checkpoint questions before marking phase 10 done in `docs/phases.md` (CLAUDE.md, Learning mode).
