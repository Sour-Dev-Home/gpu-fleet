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


def test_an_expired_lease_on_a_job_this_worker_cannot_run_frees_the_group(db_url):
    # The test above re-takes the expired job itself; here it is out of the claimer's reach (another model),
    # so only the expiry check lets the group's next job go.
    s = make_store(db_url)
    s.add(
        "a",
        "b" * 64,
        "claude-opus",
        "agent-v1",
        data_class="derived",
        now=NOW,
        serial_group="geometry",
    )
    add(s, "b", "geometry")
    assert (
        s.claim(NOW, 60, {"derived"}, {"agent-v1"}, {"claude-opus"}, leased_by="w1").job_id == "a"
    )
    assert claim(s, by="w2") is None
    assert claim(s, by="w2", now=NOW + 60).job_id == "b"


def add_opus(s, job_id, group):
    s.add(
        job_id,
        "b" * 64,
        "claude-opus",
        "agent-v1",
        data_class="derived",
        now=NOW,
        serial_group=group,
    )


def claim_opus(s, by="w1", now=NOW):
    return s.claim(now, 60, {"derived"}, {"agent-v1"}, {"claude-opus"}, leased_by=by)


def unexpired_leases(s, now):
    with s.pool.connection() as conn:
        rows = conn.execute(
            "SELECT job_id FROM jobs WHERE state = 'leased' AND lease_expires_at > %s ORDER BY job_id",
            (now,),
        ).fetchall()
    return [r["job_id"] for r in rows]


def test_a_late_heartbeat_cannot_revive_an_expired_lease_while_its_group_is_busy(db_url):
    # a expired, b took the group; a's late worker must not renew a, or a and b both hold the group.
    s = make_store(db_url)
    add_opus(s, "a", "geometry")
    add(s, "b", "geometry")
    got = claim_opus(s)
    assert claim(s, by="w2", now=NOW + 60).job_id == "b"
    assert s.heartbeat("a", got.lease_token, NOW + 61, 60) is None
    assert unexpired_leases(s, NOW + 61) == ["b"]


def test_an_expired_serial_lease_whose_group_is_free_still_renews(db_url):
    s = make_store(db_url)
    add_opus(s, "a", "geometry")
    add(s, "b", "geometry")
    got = claim_opus(s)
    assert s.heartbeat("a", got.lease_token, NOW + 61, 60) == NOW + 121
    assert claim(s, by="w2", now=NOW + 61) is None


def test_an_expired_serial_heartbeat_waits_for_the_serial_lock(db_url):
    # Without the lock a claim and a late heartbeat could both see the group free and both hold it.
    s = make_store(db_url)
    add(s, "a", "geometry")
    got = claim(s)
    holder = psycopg.connect(db_url, autocommit=True)
    try:
        holder.execute("SELECT pg_advisory_lock(%s::integer, 0)", (SERIAL_LOCK_SPACE,))
        out = []
        t = threading.Thread(
            target=lambda: out.append(s.heartbeat("a", got.lease_token, NOW + 61, 60))
        )
        t.start()
        t.join(0.5)
        assert t.is_alive(), "an expired serial heartbeat did not wait for the serial lock"
        holder.execute("SELECT pg_advisory_unlock(%s::integer, 0)", (SERIAL_LOCK_SPACE,))
        t.join(10)
        assert not t.is_alive() and out == [NOW + 121]
    finally:
        holder.close()


def test_a_live_serial_heartbeat_takes_no_lock(db_url):
    s = make_store(db_url)
    add(s, "a", "geometry")
    got = claim(s)
    holder = psycopg.connect(db_url, autocommit=True)
    try:
        holder.execute("SELECT pg_advisory_lock(%s::integer, 0)", (SERIAL_LOCK_SPACE,))
        out = []
        t = threading.Thread(
            target=lambda: out.append(s.heartbeat("a", got.lease_token, NOW + 1, 60))
        )
        t.start()
        t.join(5)
        assert not t.is_alive() and out == [NOW + 61]
    finally:
        holder.close()


def test_a_lost_lease_heartbeat_takes_no_lock(db_url):
    s = make_store(db_url)
    add(s, "a")
    got = claim(s)
    assert s.cancel("a") == "cancelled"
    holder = psycopg.connect(db_url, autocommit=True)
    try:
        holder.execute("SELECT pg_advisory_lock(%s::integer, 0)", (SERIAL_LOCK_SPACE,))
        out = []
        t = threading.Thread(
            target=lambda: out.append(s.heartbeat("a", got.lease_token, NOW + 1, 60))
        )
        t.start()
        t.join(5)
        assert not t.is_alive() and out == [None]
    finally:
        holder.close()


def test_a_claim_takes_no_lock_while_only_a_busy_groups_jobs_wait(db_url):
    # Every waiting serial job is behind a busy group: nothing the lock could hand out, so do not queue on it.
    s = make_store(db_url)
    add(s, "a", "geometry")
    add(s, "b", "geometry")
    add(s, "c")
    assert claim(s).job_id == "a"
    holder = psycopg.connect(db_url, autocommit=True)
    try:
        holder.execute("SELECT pg_advisory_lock(%s::integer, 0)", (SERIAL_LOCK_SPACE,))
        got = []
        t = threading.Thread(target=lambda: got.append(claim(s, by="w2")))
        t.start()
        t.join(5)
        assert not t.is_alive() and got[0].job_id == "c"
    finally:
        holder.close()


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
