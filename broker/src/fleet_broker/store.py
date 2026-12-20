"""The broker's job table, in PostgreSQL (ADR 0020).

Every state change is a single SQL statement (autocommit), and a claim locks the row it picks
with FOR UPDATE SKIP LOCKED, so two workers can never claim the same job and never wait for
each other either.

Times are the broker's wall clock (time.time()), passed in as `now` so tests use plain
numbers. Only the broker compares them; workers only ever see durations (ttl_seconds).

A connection is held only while SQL runs: every method checks one out of the pool, runs its
statements and gives it back.
"""

import hashlib
import secrets
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any, Literal

import psycopg
from psycopg import Connection
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolClosed, PoolTimeout

from . import addressing

# The pool's numbers (ADR 0020). 20 requests/s x 3 ms of SQL each is ~0.06 connections busy
# (Little's law), so 4 is generous. max_instances(3) x 4 = 12 stays under Cloud SQL's
# smallest-tier connection limit.
POOL_MAX_SIZE = 4
POOL_TIMEOUT = 2.0  # seconds to wait for a free connection before answering 503
POOL_MAX_LIFETIME = 1800.0  # recycle connections: survives failovers and maintenance restarts
# Session limits, set on every pooled connection (a stuck query or transaction must not hold
# one of four connections for long).
SESSION_SETTINGS = {
    "statement_timeout": "5s",
    "idle_in_transaction_session_timeout": "10s",
    "lock_timeout": "3s",
}
# Arbitrary, fixed: the advisory lock concurrent instances take while migrating.
MIGRATION_LOCK_KEY = 0x666C656574  # "fleet"
MIGRATE_CONNECT_TIMEOUT = 10.0  # at startup the database may still be coming up

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    seq              BIGINT GENERATED ALWAYS AS IDENTITY,  -- FIFO order (Postgres has no rowid)
    job_id           TEXT PRIMARY KEY,
    input_sha256     TEXT NOT NULL,
    model            TEXT NOT NULL,
    prompt_version   TEXT NOT NULL,
    state            TEXT NOT NULL DEFAULT 'queued'
                     CHECK (state IN ('queued', 'leased', 'done', 'dead', 'cancelled')),
    attempts         INTEGER NOT NULL DEFAULT 0,  -- how many times the job was leased
    lease_token      TEXT,                        -- sha256 of the lease token, set while leased
    lease_expires_at DOUBLE PRECISION,            -- broker wall clock, set while leased
    result_key       TEXT,                        -- set when done
    context_sha256   TEXT,                        -- NULL: no context (ADR 0012)
    data_class       TEXT,                        -- NULL: treated as footage (ADR 0015)
    enqueued_at      DOUBLE PRECISION,            -- broker wall clock; NULL for rows before ADR 0018
    done_at          DOUBLE PRECISION,            -- set by the first accepted completion
    result_sha256    TEXT,                        -- hex SHA-256 the worker declared at /upload-url (ADR 0025)
    result_size      BIGINT,                      -- and the length it declared
    batch            TEXT,                        -- label of the batch it belongs to (ADR 0038)
    leased_by        TEXT,                        -- registry token name of the latest lease
    done_by          TEXT,                        -- registry token name of the first accepted completion
    last_error       TEXT,                        -- "<reason>: <detail>" of the latest /fail (ADR 0039)
    scene            TEXT,                        -- counter id of the scene a footage job belongs to
    shot             INTEGER,                     -- its position in the scene (ADR 0039)
    leased_at        DOUBLE PRECISION,            -- broker wall clock when the latest lease was granted
    transport        TEXT,                        -- NULL: input and result through the broker; 'tailnet' (ADR 0117)
    requires         TEXT[],                      -- NULL: none; else every name must be in the lease's holds
    pinned_to        TEXT,                        -- NULL: any worker; else only this registry token name
    serial_group     TEXT                         -- NULL: none; at most one unexpired lease per group (ADR 0117)
);
"""

# Columns added after the first release, as (name, SQL type). CREATE TABLE IF NOT EXISTS
# skips a table that already exists, so an older database gets these with ALTER TABLE.
# Expand only (ADR 0012): add nullable columns, never rename or drop, so old rows and older
# code (a rolling deploy runs both) keep working. Postgres adds a nullable column without
# rewriting the table.
MIGRATIONS = [
    ("context_sha256", "TEXT"),
    ("data_class", "TEXT"),
    ("enqueued_at", "DOUBLE PRECISION"),  # ADR 0018: queue age and the enqueue-to-done SLO
    ("done_at", "DOUBLE PRECISION"),
    ("result_sha256", "TEXT"),  # ADR 0025: what /upload-url signed, checked again at /complete
    ("result_size", "BIGINT"),
    ("batch", "TEXT"),  # ADR 0038: NULL for jobs enqueued without one
    ("leased_by", "TEXT"),  # the token's name, from the broker's registry, never from the worker
    ("done_by", "TEXT"),
    ("last_error", "TEXT"),  # ADR 0039: what /fail reported, shown next to a dead job
    ("scene", "TEXT"),  # ADR 0039: ordering metadata, not part of the result key
    ("shot", "INTEGER"),
    # When the latest lease was granted (the claim's `now`); heartbeats do not move it. With
    # done_at it gives the service time, and the timeline's bars.
    ("leased_at", "DOUBLE PRECISION"),
    # ADR 0117: agent jobs. 'tailnet': the broker holds only the brief's and the hand-back's hashes.
    ("transport", "TEXT"),
    ("requires", "TEXT[]"),  # names the lease's holds must all include
    ("pinned_to", "TEXT"),  # a follow-up goes back to the worker that did the job
    ("serial_group", "TEXT"),
    # ADR 0130: ids of jobs that must be done before this one is leased; NULL: none. Only existing jobs can be named
    # (checked at POST /jobs), and re-posting a job changes nothing, so an id never refers forward: no cycle.
    ("after_jobs", "TEXT[]"),
    # ADR 0130: a job given back by a worker (POST /release) is not offered again before this time (broker wall
    # clock), so one that waits on a merge does not hold the head of the queue.
    ("not_before", "DOUBLE PRECISION"),
]

# Serves the claim: the oldest available job, in FIFO order, without sorting. Done and dead
# jobs (the bulk of a long-lived table) are not in it.
# (name, SQL): migrate() checks the name before running the SQL, so a start never takes the SHARE
# lock CREATE INDEX holds even when the index exists. A test checks each name is in its SQL.
INDEXES = [
    (
        "jobs_open_seq_idx",
        (
            "CREATE INDEX IF NOT EXISTS jobs_open_seq_idx ON jobs (seq)"
            " WHERE state IN ('queued', 'leased')"
        ),
    ),
    # The progress view reads one batch by state (ADR 0038); jobs without a batch stay out of it.
    (
        "jobs_batch_state_idx",
        (
            "CREATE INDEX IF NOT EXISTS jobs_batch_state_idx ON jobs (batch, state)"
            " WHERE batch IS NOT NULL"
        ),
    ),
    # SERIAL_WAITING_SQL runs on every claim (ADR 0117): this keeps it to the open serial jobs, a handful, however
    # long the table grows. Jobs without a serial group (nearly all) stay out of it.
    (
        "jobs_open_serial_idx",
        (
            "CREATE INDEX IF NOT EXISTS jobs_open_serial_idx ON jobs (serial_group)"
            " WHERE serial_group IS NOT NULL AND state IN ('queued', 'leased')"
        ),
    ),
]

# Which jobs a caller may and can take now. One text, used by the claim and by the count that
# GET /queue reports (Q119), so "N waiting" means "N leases would succeed" for an uncapped token. A token
# with max_leases (ADR 0044) gets at most its cap: CAP_SQL below is the claim's alone.
AVAILABLE_SQL = """
    (state = 'queued' OR (state = 'leased' AND lease_expires_at <= %(now)s))
      AND attempts < %(max_attempts)s
      AND COALESCE(data_class, 'footage') = ANY(%(clearance)s)
      AND prompt_version = ANY(%(capabilities)s)
      AND model = ANY(%(models)s)
      AND COALESCE(requires, '{}') <@ %(holds)s::text[]
      AND (pinned_to IS NULL OR pinned_to = %(by)s)
      AND (not_before IS NULL OR not_before <= %(now)s)
      AND (after_jobs IS NULL OR (
          SELECT count(*) FROM jobs AS pre
          WHERE pre.job_id = ANY(jobs.after_jobs) AND pre.state = 'done'
      ) = cardinality(after_jobs))
"""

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
# Is there a serial job the lock could hand out? Not one whose group is busy: while a group runs, its waiting jobs
# must not make every claim queue on the fleet-wide lock. Safe unlocked: CLAIM_SQL never takes a serial job.
SERIAL_WAITING_SQL = (
    f"SELECT EXISTS (SELECT 1 FROM jobs WHERE {AVAILABLE_SQL} AND serial_group IS NOT NULL {FREE_SERIAL_SQL})"
    " AS waiting"
)
# Heartbeat (ADR 0117): any lease but an expired serial one renews with no lock.
HEARTBEAT_SQL = """
UPDATE jobs SET lease_expires_at = %(expires)s
WHERE job_id = %(job_id)s AND lease_token = %(token)s AND state = 'leased'
  AND (serial_group IS NULL OR lease_expires_at > %(now)s)
RETURNING lease_expires_at
"""
# Under the serial lock: an expired serial lease renews only while no other job of its group holds an unexpired
# lease, or a late worker would bring back a second lease in a group that a new claim already took.
EXPIRED_SERIAL_SQL = """
SELECT 1 FROM jobs
WHERE job_id = %(job_id)s AND lease_token = %(token)s AND state = 'leased'
  AND serial_group IS NOT NULL AND lease_expires_at <= %(now)s
"""
HEARTBEAT_SERIAL_SQL = f"""
UPDATE jobs SET lease_expires_at = %(expires)s
WHERE job_id = %(job_id)s AND lease_token = %(token)s AND state = 'leased'
  AND serial_group IS NOT NULL AND lease_expires_at <= %(now)s
  {FREE_SERIAL_SQL}
RETURNING lease_expires_at
"""


# The claim: ONE statement. The CTE picks the oldest available job that matches and locks it;
# SKIP LOCKED passes over rows another claim holds instead of waiting, so concurrent workers
# take different jobs. The UPDATE then leases the locked row.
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


# The progress view (ADR 0038). The latest thing that happened to a job: enqueued, leased (or
# heartbeat: lease_expires_at - ttl) or done. GREATEST ignores NULLs.
ACTIVITY_SQL = "GREATEST(enqueued_at, done_at, lease_expires_at - %(ttl)s)"
# A lease that ran out at max attempts is dead, but only a claim writes that (lazy expiry); a view
# read while the queue is idle (KEDA at zero) must not show it as leased forever (ADR 0038).
EFFECTIVE_STATE_SQL = (
    "CASE WHEN state = 'leased' AND lease_expires_at <= %(now)s AND attempts >= %(max_attempts)s"
    " THEN 'dead' ELSE state END"
)
VISIBLE_SQL = "COALESCE(data_class, 'footage') = ANY(%(clearance)s)"
BATCH_LIST_LIMIT = 50
BATCH_LIST_DAYS = 30  # the batch list only shows batches with activity this recent
DEAD_LIST_LIMIT = 20
SCENE_LIST_LIMIT = 200  # scenes counted in the batch view (ADR 0039)
TIMELINE_LIMIT = 2000  # jobs in one batch timeline; past it the answer says `truncated`
RATE_WINDOW_SECONDS = 900.0  # "done in the last 15 min": the rate the ETA uses
STATES = ("queued", "leased", "done", "dead", "cancelled")


def _zero_states() -> dict[str, int]:
    return dict.fromkeys(STATES, 0)


def _digest(lease_token: str) -> str:
    """What the table stores instead of the token (docs/security.md, before phase 4), so a read
    of the database can't take over a lease. Plain SHA-256 is enough: a token has 128 random
    bits, so there's nothing to guess and no salt or slow hash is needed (those protect
    passwords, which people choose)."""
    return hashlib.sha256(lease_token.encode()).hexdigest()


def _configure(conn: Connection) -> None:
    for name, value in SESSION_SETTINGS.items():  # constants above, never input
        conn.execute(f"SET {name} = '{value}'")


def make_pool(
    database_url: str, *, timeout: float = POOL_TIMEOUT, max_size: int = POOL_MAX_SIZE
) -> ConnectionPool:
    """The app's one pool, already open. Closing it is the owner's job (the app's lifespan).

    The URL holds the password: nothing here puts it in a message or a log line."""
    try:
        conninfo_to_dict(database_url)
    except psycopg.Error:
        # libpq's message can quote part of the string: say only that it's malformed
        raise ValueError("the database URL is not a valid PostgreSQL connection string") from None
    pool = ConnectionPool(
        database_url,
        min_size=0,  # no idle connections held while the broker is quiet (it scales to zero)
        max_size=max_size,
        timeout=timeout,
        max_lifetime=POOL_MAX_LIFETIME,
        check=ConnectionPool.check_connection,  # a dead connection is replaced, not handed out
        configure=_configure,
        kwargs={"autocommit": True, "row_factory": dict_row},  # each statement its own transaction
        name="broker",
        open=False,
    )
    pool.open()
    return pool


def is_unavailable(exc: BaseException) -> bool:
    """Is this error "the database can't answer right now", where retrying later can help?

    Yes: no connection (refused, dropped, unknown database), no free pooled connection in time,
    a statement or lock timeout, a restarting or full server. No: everything else (a missing
    table, a constraint, a bug) is a real fault and stays a 500 (ADR 0020, ADR 0016)."""
    if isinstance(exc, PoolTimeout | PoolClosed):
        return True
    if not isinstance(exc, psycopg.OperationalError):
        return False
    state = exc.sqlstate
    return (
        state is None  # client side: connection refused, closed, timed out
        or state.startswith("08")  # connection exception
        or state
        in {
            "57014",  # query_canceled: statement_timeout
            "55P03",  # lock_not_available: lock_timeout
            "57P01",  # admin_shutdown
            "57P02",  # crash_shutdown
            "57P03",  # cannot_connect_now: starting up or shutting down
            "53300",  # too_many_connections
            "40P01",  # deadlock_detected: one side is rolled back, the retry succeeds
            "40001",  # serialization_failure: likewise
        }
    )


@dataclass(frozen=True)
class Claim:
    """A job handed to a worker: what to run, plus the lease that proves it's theirs."""

    job_id: str
    input_sha256: str
    model: str
    prompt_version: str
    lease_token: str
    lease_expires_at: float
    attempts: int
    context_sha256: str | None = None
    data_class: str = "footage"  # the S3 key prefix (ADR 0025); a NULL in the table is footage
    transport: str | None = None  # 'tailnet': no URLs, result declared by hash (ADR 0117)


@dataclass(frozen=True)
class Completion:
    """An accepted completion. `first` is False for a repeat (a retry after a lost response),
    so a metric counts each job once."""

    model: str
    prompt_version: str
    data_class: str
    enqueued_at: float | None
    done_at: float | None
    first: bool
    leased_at: float | None = None  # when the latest lease began, and whose it was
    leased_by: str | None = None


@dataclass(frozen=True)
class QueueStats:
    """What the queue looks like right now (ADR 0018 gauges)."""

    # (state, data_class) -> job count. state adds 'expired': leased, lease run out, not yet
    # re-leased (lazy expiry keeps such rows in 'leased' until the next claim).
    counts: dict[tuple[str, str], int]
    oldest_available_enqueued_at: float | None  # None: nothing available, or only pre-ADR-0018 rows
    # (model, prompt_version, data_class) -> jobs a worker could take now: queued, or leased with
    # a lease that ran out and attempts to spare. Feeds fleet.jobs.unclaimable (ADR 0026).
    waiting: dict[tuple[str, str, str], int] = field(default_factory=dict)


def result_key_for(job: dict[str, Any]) -> str:
    return addressing.result_key(
        job["input_sha256"], job["model"], job["prompt_version"], job["context_sha256"]
    )


class ResultKeyMismatch(Exception):
    """The lease holder named a result key that is not the job's content address (ADR 0023)."""


class JobStore:
    """Stateless apart from the pool it was given: one instance serves every request."""

    def __init__(self, pool: ConnectionPool, max_attempts: int = 3, migrate: bool = True) -> None:
        # A job leased this many times without completing is a "poison" job: it goes to
        # the 'dead' state for a human to look at instead of being retried forever.
        self.max_attempts = max_attempts
        self.pool = pool
        if migrate:
            self.migrate()

    def migrate(self) -> None:
        """Create the schema and add missing columns, safe to run on every start and from
        several instances at once: an advisory lock makes them take turns, so none races
        another's CREATE or ALTER. (lock_timeout bounds the wait: a stuck migrator fails the
        next one with a lock error instead of hanging it.) Add-only: see MIGRATIONS."""
        with self.pool.connection(timeout=MIGRATE_CONNECT_TIMEOUT) as conn, conn.transaction():
            # xact lock: released at commit or rollback, so a crash can't leave it held
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK_KEY,))
            conn.execute(SCHEMA)
            # ALTER TABLE takes ACCESS EXCLUSIVE even when IF NOT EXISTS finds the column, and
            # CREATE INDEX takes SHARE even when the index exists. Either would queue behind a
            # read or write of the old revision (and block every claim behind it) on each start,
            # so look first and run only what is missing.
            have = {
                r["column_name"]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_schema = current_schema() AND table_name = 'jobs'"
                )
            }
            for name, sql_type in MIGRATIONS:
                if name not in have:
                    # name and type come from the constant above, never from input
                    conn.execute(f"ALTER TABLE jobs ADD COLUMN IF NOT EXISTS {name} {sql_type}")
            self._widen_state_check(conn)
            indexes = {
                r["indexname"]
                for r in conn.execute(
                    "SELECT indexname FROM pg_indexes"
                    " WHERE schemaname = current_schema() AND tablename = 'jobs'"
                )
            }
            for name, sql in INDEXES:
                if name not in indexes:
                    conn.execute(sql)

    @staticmethod
    def _widen_state_check(conn: Connection) -> None:
        """A table made before 'cancelled' (ADR 0026) has the old CHECK on `state`, and CREATE
        TABLE IF NOT EXISTS leaves it alone. Replace it once; later starts find the new one and
        skip, so they don't take the ACCESS EXCLUSIVE lock and re-scan the table. Widening only:
        old code (a rolling deploy runs both) never writes the new state, so it is unaffected."""
        row = conn.execute(
            "SELECT pg_get_constraintdef(oid) AS def FROM pg_constraint"
            " WHERE conrelid = 'jobs'::regclass AND conname = 'jobs_state_check'"
        ).fetchone()
        if row is not None and "'cancelled'" in row["def"]:
            return
        conn.execute("ALTER TABLE jobs DROP CONSTRAINT IF EXISTS jobs_state_check")
        conn.execute(
            "ALTER TABLE jobs ADD CONSTRAINT jobs_state_check"
            " CHECK (state IN ('queued', 'leased', 'done', 'dead', 'cancelled'))"
        )

    def add(
        self,
        job_id: str,
        input_sha256: str,
        model: str,
        prompt_version: str,
        context_sha256: str | None = None,
        data_class: str | None = None,
        now: float | None = None,
        batch: str | None = None,
        scene: str | None = None,
        shot: int | None = None,
        transport: str | None = None,
        requires: list[str] | None = None,
        pinned_to: str | None = None,
        serial_group: str | None = None,
        after: list[str] | None = None,
    ) -> None:
        """Queue a job. Adding the same job_id again is a no-op (idempotent enqueue): the
        first enqueue time, and the first batch, scene and shot, stay. `scene` and `shot` order
        a footage job within its cutscene (ADR 0039); they are not part of the result key.
        `after` (ADR 0130): job ids that must be done before this one is leased; the caller checked they exist."""
        with self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO jobs (job_id, input_sha256, model, prompt_version,"
                " context_sha256, data_class, enqueued_at, batch, scene, shot,"
                " transport, requires, pinned_to, serial_group, after_jobs)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (job_id) DO NOTHING",
                (
                    job_id,
                    input_sha256,
                    model,
                    prompt_version,
                    context_sha256,
                    data_class,
                    now,
                    batch,
                    scene,
                    shot,
                    transport,
                    list(requires) if requires is not None else None,
                    pinned_to,
                    serial_group,
                    list(after) if after is not None else None,
                ),
            )

    def existing(self, job_ids: list[str]) -> set[str]:
        """Which of these job ids exist (ADR 0130: `after` may name only jobs already in the table)."""
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT job_id FROM jobs WHERE job_id = ANY(%s)", (list(job_ids),)
            ).fetchall()
        return {r["job_id"] for r in rows}

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self.pool.connection() as conn:
            return conn.execute("SELECT * FROM jobs WHERE job_id = %s", (job_id,)).fetchone()

    def job_states(self, job_ids: list[str], now: float) -> dict[str, dict[str, Any]]:
        """job_id -> {job_id, state, attempts, result_key, data_class} for the ids that exist (ADR 0069). The
        state is the effective one: a lease that ran out at max attempts is dead (EFFECTIVE_STATE_SQL)."""
        args = {"ids": list(job_ids), "now": now, "max_attempts": self.max_attempts}
        with self.pool.connection() as conn:
            rows = conn.execute(
                f"SELECT job_id, {EFFECTIVE_STATE_SQL} AS state, attempts, result_key,"
                " COALESCE(data_class, 'footage') AS data_class, transport, result_sha256, done_by"
                " FROM jobs WHERE job_id = ANY(%(ids)s)",
                args,
            ).fetchall()
        return {r["job_id"]: r for r in rows}

    def claim(
        self,
        now: float,
        ttl_seconds: float,
        clearance: Collection[str],
        capabilities: Collection[str],
        models: Collection[str],
        leased_by: str | None = None,
        max_leases: int | None = None,
        holds: Collection[str] = (),
    ) -> Claim | None:
        """Lease the oldest available job the caller may and can run, or None if there is none.
        `leased_by` is the caller's registry token name, recorded on the row (ADR 0038).

        May: the job's data class (NULL counts as footage) is in `clearance`. Can: its prompt
        version is in `capabilities` and its model in `models` (ADR 0015). Other jobs are
        skipped, stay queued and never burn an attempt.

        Available means queued, or leased with an expired lease (lazy expiry: no reaper
        process). Re-leasing gives a new token, so the old worker's heartbeats now fail.
        The claim itself must be ONE statement, so no other worker can take the same job.

        `max_leases` (ADR 0044): at most this many unexpired leases held by `leased_by` at once; at
        the cap the answer is None, the same as an empty queue. None: no cap. Capped claims of one
        token take turns under an advisory lock, so two at once cannot both pass the count.

        `holds`: the requirement names the caller reports (ADR 0117); a job is leased only if its
        `requires` are all among them, and a pinned job only to its `pinned_to` token.

        A job with a serial group (ADR 0117) is leased only while no other job of its group holds an
        unexpired lease; claims that could take one take turns under SERIAL_LOCK_SPACE. Lock order is
        fixed: the token's cap lock (LEASE_CAP_LOCK_SPACE) first, then the serial lock, so two claims
        never wait on each other's locks.
        """
        if max_leases is not None and leased_by is None:
            raise ValueError("a lease cap needs the token's name (leased_by)")
        # unguessable: only the leaseholder can heartbeat or complete
        token = secrets.token_urlsafe(16)
        clearance, capabilities, models = list(clearance), list(capabilities), list(models)
        if not (clearance and capabilities and models):
            return None  # nothing can match
        params = {
            "now": now,
            "max_attempts": self.max_attempts,
            "clearance": clearance,
            "capabilities": capabilities,
            "models": models,
            "token": _digest(token),
            "expires": now + ttl_seconds,
            "by": leased_by,
            "max_leases": max_leases,
            "holds": list(holds),
        }
        with self.pool.connection() as conn:
            # Dead-letter first: an expired job that used up its attempts must never be
            # claimed again (the claim also skips it). Hands nothing out, so it doesn't need
            # to be atomic with the claim.
            conn.execute(
                "UPDATE jobs SET state = 'dead'"
                " WHERE state = 'leased' AND lease_expires_at <= %s AND attempts >= %s",
                (now, self.max_attempts),
            )
            with conn.transaction():
                # Lock order: the cap lock first, the serial lock second (never the reverse), so a capped
                # claim and a serial claim cannot deadlock.
                if max_leases is not None:
                    conn.execute(
                        "SELECT pg_advisory_xact_lock(%s::integer, hashtext(%s))",
                        (LEASE_CAP_LOCK_SPACE, leased_by),
                    )
                # Serial groups (ADR 0117): look without a lock; only a claim that could take a serial job queues
                # on the lock, and under it reads the groups' leases fresh (READ COMMITTED: a new snapshot per
                # statement), so two such claims never both see a group free.
                serial = conn.execute(SERIAL_WAITING_SQL, params).fetchone()["waiting"]
                if serial:
                    conn.execute(
                        "SELECT pg_advisory_xact_lock(%s::integer, 0)", (SERIAL_LOCK_SPACE,)
                    )
                row = conn.execute(CLAIM_SERIAL_SQL if serial else CLAIM_SQL, params).fetchone()
        if row is None:
            return None
        return Claim(**row, lease_token=token)  # the only place the token itself goes

    def claimable(
        self,
        now: float,
        clearance: Collection[str],
        capabilities: Collection[str],
        models: Collection[str],
        holds: Collection[str] = (),
    ) -> int:
        """How many jobs claim() would hand this caller now. Read-only, one COUNT (Q119)."""
        clearance, capabilities, models = list(clearance), list(capabilities), list(models)
        if not (clearance and capabilities and models):
            return 0
        with self.pool.connection() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS n FROM jobs WHERE {AVAILABLE_SQL}",
                {
                    "now": now,
                    "max_attempts": self.max_attempts,
                    "clearance": clearance,
                    "capabilities": capabilities,
                    "models": models,
                    "holds": list(holds),
                    "by": None,  # a pinned job is never counted for the anonymous queue reader
                },
            ).fetchone()
        return row["n"]

    def heartbeat(
        self, job_id: str, lease_token: str, now: float, ttl_seconds: float
    ) -> float | None:
        """Extend the lease and return its new expiry, or None if the caller lost it.

        The token is ownership: if the job was re-leased (new token), completed, or
        dead-lettered, no row matches and the heartbeat fails. A lease that expired but
        that nobody re-leased yet can still be renewed, except a serial one (ADR 0117) while
        another job of its group holds an unexpired lease: that check runs under the serial lock.
        """
        params = {
            "expires": now + ttl_seconds,
            "job_id": job_id,
            "token": _digest(lease_token),
            "now": now,
        }
        with self.pool.connection() as conn:
            row = conn.execute(HEARTBEAT_SQL, params).fetchone()
            # Only an expired serial lease this token holds queues on the lock; a lost lease answers at once.
            if row is None and conn.execute(EXPIRED_SERIAL_SQL, params).fetchone() is not None:
                with conn.transaction():
                    conn.execute(
                        "SELECT pg_advisory_xact_lock(%s::integer, 0)", (SERIAL_LOCK_SPACE,)
                    )
                    row = conn.execute(HEARTBEAT_SERIAL_SQL, params).fetchone()
        return None if row is None else row["lease_expires_at"]

    def holder_key(self, job_id: str, lease_token: str, result_key: str) -> tuple[str, str] | None:
        """(result key, data class) of the job, both from its own row, never the caller's, if
        the caller holds its lease, else None. Raises ResultKeyMismatch if `result_key` is not
        that key (ADR 0023). Changes nothing: /upload-url asks S3 about the key only after this."""
        with self.pool.connection() as conn:
            job = conn.execute(
                "SELECT input_sha256, model, prompt_version, context_sha256,"
                " COALESCE(data_class, 'footage') AS data_class FROM jobs"
                " WHERE job_id = %s AND lease_token = %s AND state = 'leased'",
                (job_id, _digest(lease_token)),
            ).fetchone()
        if job is None:
            return None
        key = result_key_for(job)
        if key != result_key:
            raise ResultKeyMismatch(job_id)
        return key, job["data_class"]

    def declare_result(self, job_id: str, lease_token: str, sha256: str, size: int) -> bool:
        """Record the SHA-256 (hex) and length of the result the lease holder is about to upload,
        or of the one already stored (ADR 0025). /complete compares the stored object with this.
        A second call replaces the first. False if the caller no longer holds the lease."""
        with self.pool.connection() as conn:
            row = conn.execute(
                "UPDATE jobs SET result_sha256 = %s, result_size = %s"
                " WHERE job_id = %s AND lease_token = %s AND state = 'leased' RETURNING job_id",
                (sha256, size, job_id, _digest(lease_token)),
            ).fetchone()
        return row is not None

    def upload_facts(self, job_id: str, lease_token: str) -> dict[str, Any] | None:
        """For the holder of the lease on a leased or done job: the declared upload and the
        fields of its result key. None for anyone else, so nothing is revealed about the job."""
        with self.pool.connection() as conn:
            return conn.execute(
                "SELECT state, input_sha256, model, prompt_version, context_sha256,"
                " COALESCE(data_class, 'footage') AS data_class,"
                " result_sha256, result_size, transport FROM jobs"
                " WHERE job_id = %s AND lease_token = %s AND state IN ('leased', 'done')",
                (job_id, _digest(lease_token)),
            ).fetchone()

    def complete(
        self,
        job_id: str,
        lease_token: str,
        result_key: str,
        now: float | None = None,
        done_by: str | None = None,
    ) -> Completion | None:
        """Mark the job done with its result key. A Completion if accepted, else None.

        Idempotent: repeating the same completion (a retry after a lost response) is
        accepted again, with first=False. A stale token is refused (None).

        The key is recomputed from the job's own stored fields; a different one raises
        ResultKeyMismatch, whether the job is leased or already done, and changes nothing.
        Only the holder of the job's current token is told (a stale token gets None, so
        nobody learns anything about a job they do not hold).
        """
        facts = (
            "model, prompt_version, COALESCE(data_class, 'footage') AS data_class,"
            " enqueued_at, done_at, leased_at, leased_by"
        )
        with self.pool.connection() as conn:
            job = conn.execute(
                "SELECT input_sha256, model, prompt_version, context_sha256 FROM jobs"
                " WHERE job_id = %s AND lease_token = %s AND state IN ('leased', 'done')",
                (job_id, _digest(lease_token)),
            ).fetchone()
            if job is not None and result_key_for(job) != result_key:
                raise ResultKeyMismatch(job_id)
            # The first completion moves leased -> done, atomically: only one caller can win it.
            # (Telling "first" apart by time would miscount a retry within the same clock tick.)
            row = conn.execute(
                "UPDATE jobs SET state = 'done', result_key = %s, done_at = %s, done_by = %s"
                " WHERE job_id = %s AND lease_token = %s AND state = 'leased'"
                f" RETURNING {facts}",
                (result_key, now, done_by, job_id, _digest(lease_token)),
            ).fetchone()
            if row is not None:
                return Completion(**row, first=True)
            # A repeat of the same completion: accepted, nothing to write.
            row = conn.execute(
                f"SELECT {facts} FROM jobs"
                " WHERE job_id = %s AND lease_token = %s AND state = 'done' AND result_key = %s",
                (job_id, _digest(lease_token), result_key),
            ).fetchone()
        return None if row is None else Completion(**row, first=False)

    def fail(
        self, job_id: str, lease_token: str, last_error: str, retryable: bool
    ) -> Literal["requeued", "dead"] | None:
        """The lease holder reports a failed attempt (ADR 0039). The lease ends now: the job goes
        back to 'queued' if `retryable` and attempts < max_attempts, else to 'dead'. `last_error`
        is stored as given. None if the caller no longer holds the lease (the usual 409).

        The claim already counted this attempt (attempts + 1 when it leased), so the fail adds
        nothing: a job that fails max_attempts times retryably is dead, exactly as if every lease
        had run out. One conditional UPDATE on the lease token and 'leased', so a repeat of the
        same fail, a fail racing a completion or a cancel, and a fail after a re-lease each find
        no row. `leased_by` and the other lease columns are left as they were."""
        with self.pool.connection() as conn:
            row = conn.execute(
                "UPDATE jobs SET last_error = %(error)s,"
                " state = CASE WHEN %(retryable)s AND attempts < %(max_attempts)s"
                "   THEN 'queued' ELSE 'dead' END"
                " WHERE job_id = %(job_id)s AND lease_token = %(token)s AND state = 'leased'"
                " RETURNING state",
                {
                    "error": last_error,
                    "retryable": retryable,
                    "max_attempts": self.max_attempts,
                    "job_id": job_id,
                    "token": _digest(lease_token),
                },
            ).fetchone()
        if row is None:
            return None
        return "requeued" if row["state"] == "queued" else "dead"

    def release(self, job_id: str, lease_token: str, now: float, delay_seconds: float) -> bool:
        """ADR 0130: the lease holder gives the job back without a fault: it goes to 'queued', the attempt the claim
        counted is taken off again, and it is not offered before now + delay (a job waiting on a merge must not hold
        the head of the queue). False if the caller no longer holds the lease. One conditional UPDATE."""
        with self.pool.connection() as conn:
            row = conn.execute(
                "UPDATE jobs SET state = 'queued', attempts = GREATEST(attempts - 1, 0),"
                " lease_token = NULL, lease_expires_at = NULL, not_before = %s"
                " WHERE job_id = %s AND lease_token = %s AND state = 'leased' RETURNING job_id",
                (now + delay_seconds, job_id, _digest(lease_token)),
            ).fetchone()
        return row is not None

    def block(
        self, job_id: str, lease_token: str, last_error: str
    ) -> Literal["blocked", "no_predecessor"] | None:
        """ADR 0130: the lease holder reports that a predecessor will never merge: the job is dead at once. Only a job
        that has an `after` list can be ended this way, so a token cannot kill an ordinary job (Q161); the app also
        requires a derived or footage token. "blocked": done. "no_predecessor": the caller holds the lease but the job
        has no `after`, nothing changed. None: the caller does not hold the lease."""
        with self.pool.connection() as conn:
            row = conn.execute(
                "UPDATE jobs SET state = 'dead', last_error = %s"
                " WHERE job_id = %s AND lease_token = %s AND state = 'leased'"
                " AND after_jobs IS NOT NULL RETURNING job_id",
                (last_error, job_id, _digest(lease_token)),
            ).fetchone()
            if row is not None:
                return "blocked"
            held = conn.execute(
                "SELECT 1 FROM jobs WHERE job_id = %s AND lease_token = %s AND state = 'leased'",
                (job_id, _digest(lease_token)),
            ).fetchone()
        return "no_predecessor" if held is not None else None

    def requeue(self, job_id: str, now: float) -> Literal["requeued", "not_dead"] | None:
        """The admin's way back from dead (ADR 0039, Q161): a dead job, or one that is dead only
        because its last lease ran out at max attempts and no claim has written that yet, goes to
        'queued' with attempts 0, last_error and the lease token and expiry cleared (`leased_by`
        stays: it is history). None: no such job. "not_dead": any other state. One conditional
        UPDATE, so a claim racing the requeue sees the job either dead or queued, never half."""
        with self.pool.connection() as conn:
            row = conn.execute(
                "UPDATE jobs SET state = 'queued', attempts = 0, last_error = NULL,"
                " lease_token = NULL, lease_expires_at = NULL"
                " WHERE job_id = %(job_id)s AND (state = 'dead' OR"
                "   (state = 'leased' AND lease_expires_at <= %(now)s"
                "    AND attempts >= %(max_attempts)s))"
                " RETURNING job_id",
                {"job_id": job_id, "now": now, "max_attempts": self.max_attempts},
            ).fetchone()
            if row is not None:
                return "requeued"
            row = conn.execute("SELECT 1 FROM jobs WHERE job_id = %s", (job_id,)).fetchone()
        return None if row is None else "not_dead"

    def cancel(self, job_id: str) -> Literal["cancelled", "already", "finished"] | None:
        """Stop a queued or leased job for good (ADR 0026): it is never leased again, and the
        lease holder's heartbeat and completion find no leased row (the usual 409, ADR 0007).

        "cancelled": it was stopped now. "already": it was cancelled before (so repeating is
        harmless). "finished": it is done or dead, which cancelling cannot undo. None: no such job.
        One conditional UPDATE, so a completion racing the cancel has exactly one winner."""
        with self.pool.connection() as conn:
            row = conn.execute(
                "UPDATE jobs SET state = 'cancelled'"
                " WHERE job_id = %s AND state IN ('queued', 'leased') RETURNING job_id",
                (job_id,),
            ).fetchone()
            if row is not None:
                return "cancelled"
            row = conn.execute("SELECT state FROM jobs WHERE job_id = %s", (job_id,)).fetchone()
        if row is None:
            return None
        return "already" if row["state"] == "cancelled" else "finished"

    def batch_list(
        self,
        clearance: Collection[str],
        ttl_seconds: float,
        now: float,
        limit: int = BATCH_LIST_LIMIT,
    ) -> list[dict[str, Any]]:
        """The most recently active batches, newest first, each with its jobs counted by state.
        Only jobs whose data class (NULL: footage) is in `clearance` are counted, and a batch with
        none is absent (ADR 0038). Activity is the latest enqueue, completion or lease time; a
        lease's time is lease_expires_at - ttl_seconds (the broker doesn't store it: the expiry
        moves forward on every heartbeat, so this is the last lease or heartbeat). Only batches
        with activity in the last BATCH_LIST_DAYS days are listed. A lease that ran out at max
        attempts counts as dead. Read-only."""
        clearance = list(clearance)
        if not clearance:
            return []
        with self.pool.connection() as conn:
            rows = conn.execute(
                f"WITH visible AS (SELECT batch, {EFFECTIVE_STATE_SQL} AS state,"
                f" {ACTIVITY_SQL} AS at FROM jobs"
                f" WHERE batch IS NOT NULL AND {VISIBLE_SQL}),"
                " recent AS (SELECT batch, MAX(at) AS last_activity FROM visible"
                "   GROUP BY batch HAVING MAX(at) >= %(cutoff)s"
                "   ORDER BY MAX(at) DESC NULLS LAST, batch DESC LIMIT %(limit)s)"
                " SELECT recent.batch, recent.last_activity, v.state, COUNT(*) AS n"
                " FROM recent JOIN visible v USING (batch) GROUP BY 1, 2, 3",
                {
                    "clearance": clearance,
                    "ttl": ttl_seconds,
                    "now": now,
                    "max_attempts": self.max_attempts,
                    "cutoff": now - BATCH_LIST_DAYS * 86400,
                    "limit": limit,
                },
            ).fetchall()
        batches: dict[str, dict[str, Any]] = {}
        for r in rows:
            b = batches.setdefault(
                r["batch"],
                {
                    "batch": r["batch"],
                    "last_activity": r["last_activity"],
                    "states": _zero_states(),
                },
            )
            b["states"][r["state"]] = r["n"]
        for b in batches.values():
            b["total"] = sum(b["states"].values())
        return sorted(
            batches.values(),
            key=lambda b: (b["last_activity"] is not None, b["last_activity"] or 0.0, b["batch"]),
            reverse=True,
        )

    def batch_timeline(
        self, batch: str, now: float, clearance: Collection[str]
    ) -> dict[str, Any] | None:
        """One row per job of the batch within `clearance`, for a per-worker swimlane; None if
        none is visible. In scene, shot, job_id order, at most TIMELINE_LIMIT rows (`truncated`
        says more exist). Names, counts and times only: never an input, result key, URL, hash or
        error text. `lease_expires_at` matters only while the state is `leased`: past `now`, the
        lease ran out and the job waits to be re-offered (a stalled bar, not a running one)."""
        clearance = list(clearance)
        if not clearance:
            return None
        args = {
            "batch": batch,
            "clearance": clearance,
            "now": now,
            "max_attempts": self.max_attempts,
            "limit": TIMELINE_LIMIT + 1,  # one more than shown: tells "exactly full" from "cut"
        }
        with self.pool.connection() as conn:
            rows = conn.execute(
                f"SELECT job_id, scene, shot, {EFFECTIVE_STATE_SQL} AS state, attempts, model,"
                " prompt_version, COALESCE(data_class, 'footage') AS data_class, enqueued_at,"
                " leased_at, lease_expires_at, leased_by, done_at, done_by FROM jobs"
                f" WHERE batch = %(batch)s AND {VISIBLE_SQL}"
                " ORDER BY scene, shot, job_id LIMIT %(limit)s",
                args,
            ).fetchall()
        if not rows:
            return None
        return {
            "batch": batch,
            "jobs": rows[:TIMELINE_LIMIT],
            "truncated": len(rows) > TIMELINE_LIMIT,
        }

    def batch_detail(
        self,
        batch: str,
        now: float,
        clearance: Collection[str],
        ttl_seconds: float,
        window_seconds: float = RATE_WINDOW_SECONDS,
    ) -> dict[str, Any] | None:
        """Progress of one batch, counting only jobs within `clearance`; None if none is visible.

        Counts by state, data class and model; the completion rate over the last `window_seconds`
        and the ETA it implies (remaining = queued + leased; None while the rate is 0); per
        worker (token name) the jobs done and the last activity; and the stuck signals: jobs
        tried twice or more, dead jobs (at most DEAD_LIST_LIMIT), and workers holding a lease
        that ran out. Only counts, names and times: never an input, result key, URL or hash.
        Read-only; a few aggregate queries that the (batch, state) index serves."""
        clearance = list(clearance)
        if not clearance:
            return None
        args = {
            "batch": batch,
            "clearance": clearance,
            "ttl": ttl_seconds,
            "now": now,
            "since": now - window_seconds,
            "limit": DEAD_LIST_LIMIT,
            "scene_limit": SCENE_LIST_LIMIT,
            "max_attempts": self.max_attempts,
        }
        where = f"batch = %(batch)s AND {VISIBLE_SQL}"
        with self.pool.connection() as conn:
            groups = conn.execute(
                f"SELECT {EFFECTIVE_STATE_SQL} AS state,"
                " COALESCE(data_class, 'footage') AS data_class, model, COUNT(*) AS n"
                f" FROM jobs WHERE {where} GROUP BY 1, 2, 3",
                args,
            ).fetchall()
            if not groups:
                return None
            recent = conn.execute(
                f"SELECT COUNT(*) AS n FROM jobs WHERE {where} AND state = 'done'"
                " AND done_at >= %(since)s",
                args,
            ).fetchone()["n"]
            done = conn.execute(
                "SELECT done_by AS name, COUNT(*) AS done, MAX(done_at) AS at FROM jobs"
                f" WHERE {where} AND state = 'done' AND done_by IS NOT NULL GROUP BY 1",
                args,
            ).fetchall()
            leases = conn.execute(
                "SELECT leased_by AS name, MAX(lease_expires_at - %(ttl)s) AS at FROM jobs"
                f" WHERE {where} AND leased_by IS NOT NULL GROUP BY 1",
                args,
            ).fetchall()
            retried = conn.execute(
                f"SELECT COUNT(*) AS n FROM jobs WHERE {where} AND attempts >= 2", args
            ).fetchone()["n"]
            dead = conn.execute(
                "SELECT job_id, attempts, leased_by AS last_leased_by, last_error FROM jobs"
                f" WHERE {where} AND {EFFECTIVE_STATE_SQL} = 'dead' ORDER BY seq LIMIT %(limit)s",
                args,
            ).fetchall()
            scenes = conn.execute(
                "SELECT scene, COUNT(*) FILTER (WHERE state = 'done') AS done, COUNT(*) AS total"
                f" FROM jobs WHERE {where} AND scene IS NOT NULL GROUP BY scene"
                " ORDER BY scene LIMIT %(scene_limit)s",
                args,
            ).fetchall()
            expired = conn.execute(
                "SELECT COALESCE(leased_by, 'unknown') AS worker, COUNT(*) AS jobs FROM jobs"
                f" WHERE {where} AND state = 'leased' AND lease_expires_at < %(now)s"
                " AND attempts < %(max_attempts)s"
                " GROUP BY 1 ORDER BY 1",
                args,
            ).fetchall()
        states, classes, models = _zero_states(), {}, {}
        for g in groups:
            states[g["state"]] += g["n"]
            classes[g["data_class"]] = classes.get(g["data_class"], 0) + g["n"]
            models[g["model"]] = models.get(g["model"], 0) + g["n"]
        workers: dict[str, dict[str, Any]] = {}
        for r in done:
            workers[r["name"]] = {"name": r["name"], "done": r["done"], "last_activity": r["at"]}
        for r in leases:
            w = workers.setdefault(r["name"], {"name": r["name"], "done": 0, "last_activity": None})
            times = [t for t in (w["last_activity"], r["at"]) if t is not None]
            w["last_activity"] = max(times) if times else None
        rate = recent / window_seconds
        remaining = states["queued"] + states["leased"]
        return {
            "batch": batch,
            "as_of": now,
            "total": sum(states.values()),
            "states": states,
            "data_classes": classes,
            "models": models,
            "done_last_15m": recent,
            "rate_per_second": rate,
            "eta_seconds": remaining / rate if rate > 0 else None,
            "workers": sorted(workers.values(), key=lambda w: w["name"]),
            "scenes": [
                {"scene": r["scene"], "done": r["done"], "total": r["total"]} for r in scenes
            ],
            "stuck": {
                "retried": retried,
                "dead": dead,
                "expired_leases": expired,
            },
        }

    def stats(self, now: float) -> QueueStats:
        """Counts by state and data class, and when the oldest available job was enqueued.

        Read-only, two aggregate queries: cheap enough to run on every metrics export."""
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT CASE WHEN state = 'leased' AND lease_expires_at <= %s THEN 'expired'"
                "   ELSE state END AS state,"
                " COALESCE(data_class, 'footage') AS data_class, COUNT(*) AS n"
                " FROM jobs GROUP BY 1, 2",
                (now,),
            ).fetchall()
            oldest = conn.execute(
                "SELECT MIN(enqueued_at) AS oldest FROM jobs"
                " WHERE state = 'queued' OR (state = 'leased' AND lease_expires_at <= %s)",
                (now,),
            ).fetchone()
            # Same "available" test as the claim; only open rows, so the partial index serves it.
            waiting_rows = conn.execute(
                "SELECT model, prompt_version, COALESCE(data_class, 'footage') AS data_class,"
                " COUNT(*) AS n FROM jobs"
                " WHERE state IN ('queued', 'leased')"
                " AND (state = 'queued' OR (lease_expires_at <= %s AND attempts < %s))"
                " GROUP BY 1, 2, 3",
                (now, self.max_attempts),
            ).fetchall()
        counts = {(row["state"], row["data_class"]): row["n"] for row in rows}
        waiting = {(r["model"], r["prompt_version"], r["data_class"]): r["n"] for r in waiting_rows}
        return QueueStats(counts, oldest["oldest"], waiting)
