"""The lease state machine, tested by its invariants (ADR 0117).

Hypothesis generates short sequences of claims, heartbeats, completions, failures and clock jumps against the real
JobStore on a real PostgreSQL, and checks after every step that the rules of leasing still hold. A guard missing from
any transition (the late heartbeat that revived an expired serial lease) shows up as a shrunk sequence, without
anyone having imagined the scenario.

A RuleBasedStateMachine cannot take pytest fixtures, so the test function builds the database (the `db_url` fixture)
and one store, and a machine class closed over them runs through run_state_machine_as_test. `@initialize` truncates
the `jobs` table, so every generated sequence starts from the same four jobs.
"""

from conftest import make_store
from fleet_broker.store import JobStore, result_key_for
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    Bundle,
    RuleBasedStateMachine,
    initialize,
    invariant,
    multiple,
    precondition,
    rule,
    run_state_machine_as_test,
)

TTL = 60
VERSION = "p1"
CLEARANCE = ["footage", "open", "derived"]
FINAL = {"done", "dead", "cancelled"}

# worker -> (models, holds, max_leases)
WORKERS = {
    "w1": (["m1", "m2"], ["game:abc"], None),
    "w2": (["m2"], [], None),
    "w3": (["m1"], [], 1),
}


def make_machine(store: JobStore):
    class LeaseMachine(RuleBasedStateMachine):
        # Every lease a claim handed out, (job_id, token), kept even after it expires or is replaced: the late
        # worker holding a stale token is exactly the case to try. A Bundle draws only from leases that exist, so
        # no step is wasted on a job nobody has claimed yet.
        leases = Bundle("leases")

        @initialize()
        def setup(self):
            with store.pool.connection() as conn:
                conn.execute("TRUNCATE jobs")
            self.now = 1000.0
            self.final: dict[str, str] = {}
            self.leased_once = False
            # Distinct enqueue times: the claim takes the oldest, so a run is repeatable and the story below is reachable.
            store.add(
                "a1",
                "i1",
                "m1",
                VERSION,
                serial_group="g1",
                requires=["game:abc"],
                transport="tailnet",
                now=990.0,
            )
            store.add("a2", "i2", "m2", VERSION, serial_group="g1", transport="tailnet", now=991.0)
            store.add("b1", "i3", "m2", VERSION, serial_group="g2", pinned_to="w2", now=992.0)
            store.add("c1", "i4", "m1", VERSION, now=993.0)

        def _rows(self):
            with store.pool.connection() as conn:
                return conn.execute(
                    "SELECT job_id, state, serial_group, requires, pinned_to, leased_by, lease_expires_at FROM jobs"
                ).fetchall()

        @rule(target=leases, worker=st.sampled_from(sorted(WORKERS)))
        def claim(self, worker):
            models, holds, cap = WORKERS[worker]
            got = store.claim(
                self.now,
                TTL,
                CLEARANCE,
                [VERSION],
                models,
                leased_by=worker,
                max_leases=cap,
                holds=holds,
            )
            self.leased_once = self.leased_once or got is not None
            return multiple() if got is None else (got.job_id, got.lease_token)

        @rule(lease=leases)
        def heartbeat(self, lease):
            store.heartbeat(lease[0], lease[1], self.now, TTL)

        @rule(lease=leases)
        def complete(self, lease):
            key = result_key_for(store.get(lease[0]))
            store.complete(lease[0], lease[1], key, now=self.now, done_by="x")

        @rule(lease=leases, retryable=st.booleans())
        def fail(self, lease, retryable):
            store.fail(lease[0], lease[1], "boom", retryable)

        @precondition(lambda self: self.leased_once)  # time only matters once a lease exists
        @rule(seconds=st.sampled_from([1, 30, 59, 61, 120]))
        def advance(self, seconds):
            self.now += seconds

        # One invariant, one read of the table per step: the four checks share a query, which lets a run try
        # about three times as many sequences in the same time.
        @invariant()
        def lease_rules_hold(self):
            rows = self._rows()
            live = [r for r in rows if r["state"] == "leased" and r["lease_expires_at"] > self.now]

            # 1. One live lease per serial group.
            groups = [r["serial_group"] for r in live if r["serial_group"] is not None]
            assert len(groups) == len(set(groups)), f"two live leases in one serial group: {groups}"

            # 2. Leases respect requirements and pins.
            for r in live:
                _, holds, _ = WORKERS[r["leased_by"]]
                assert set(r["requires"] or []) <= set(holds), (
                    f"{r['job_id']} leased by {r['leased_by']}"
                )
                assert r["pinned_to"] in (None, r["leased_by"]), (
                    f"{r['job_id']} leased by {r['leased_by']}"
                )

            # 3. The per-token cap holds: live leases per worker never exceed that worker's max_leases.
            for name, (_, _, cap) in WORKERS.items():
                held = [r["job_id"] for r in live if r["leased_by"] == name]
                assert cap is None or len(held) <= cap, f"{name} holds {held}, cap {cap}"

            # 4. Final states stay final.
            for r in rows:
                if r["job_id"] in self.final:
                    assert r["state"] == self.final[r["job_id"]], (
                        f"{r['job_id']} left {self.final[r['job_id']]}"
                    )
                elif r["state"] in FINAL:
                    self.final[r["job_id"]] = r["state"]

    return LeaseMachine


def make_serial_machine(store: JobStore):
    """A small machine for one serial group only: two jobs, two workers, three rules. Few rules and few choices make
    the claim / expire / claim / late-heartbeat story likely in every run (the full machine finds it about half the
    time). a1 needs `game:abc`, which only w1 holds, so after a1 expires w2 can reach only its group-mate a2."""

    class SerialMachine(RuleBasedStateMachine):
        leases = Bundle("leases")

        @initialize()
        def setup(self):
            with store.pool.connection() as conn:
                conn.execute("TRUNCATE jobs")
            self.now = 1000.0
            self.leased_once = False
            store.add(
                "a1", "i1", "m1", VERSION, serial_group="g1", requires=["game:abc"], now=990.0
            )
            store.add("a2", "i2", "m2", VERSION, serial_group="g1", now=991.0)

        @rule(target=leases, worker=st.sampled_from(["w1", "w2"]))
        def claim(self, worker):
            models, holds, _ = WORKERS[worker]
            got = store.claim(
                self.now, TTL, CLEARANCE, [VERSION], models, leased_by=worker, holds=holds
            )
            self.leased_once = self.leased_once or got is not None
            return multiple() if got is None else (got.job_id, got.lease_token)

        @rule(lease=leases)
        def heartbeat(self, lease):
            store.heartbeat(lease[0], lease[1], self.now, TTL)

        @precondition(lambda self: self.leased_once)
        @rule(seconds=st.sampled_from([30, 61]))  # two choices only: a lease stays live or expires
        def advance(self, seconds):
            self.now += seconds

        @invariant()
        def one_live_lease_in_the_group(self):
            with store.pool.connection() as conn:
                live = conn.execute(
                    "SELECT job_id FROM jobs WHERE serial_group = 'g1' AND state = 'leased'"
                    " AND lease_expires_at > %s",
                    (self.now,),
                ).fetchall()
            assert len(live) <= 1, f"two live leases in one serial group: {live}"

    return SerialMachine


def test_lease_invariants_hold_under_generated_sequences(db_url):
    run_state_machine_as_test(
        make_machine(make_store(db_url)),
        settings=settings(max_examples=100, stateful_step_count=15, deadline=None),
    )


def test_serial_group_invariant_holds_under_generated_sequences(db_url):
    run_state_machine_as_test(
        make_serial_machine(make_store(db_url)),
        settings=settings(max_examples=300, stateful_step_count=12, deadline=None),
    )


def test_late_heartbeat_story_keeps_the_invariants(db_url):
    """The sequence the property search found after Task 2's review, replayed exactly: w1 leases a1, the lease expires,
    w2 leases a1's group-mate a2, then w1's late heartbeat must not bring a1 back. Random search does not always
    reach it; this keeps the guard in every run. The asserts on the setup keep it from passing vacuously."""
    store = make_store(db_url)
    machine = make_machine(store)()
    machine.setup()
    first = machine.claim("w1")
    assert first[0] == "a1"
    machine.advance(61)
    second = machine.claim("w2")
    assert second[0] == "a2"
    assert store.heartbeat(first[0], first[1], machine.now, TTL) is None
    machine.lease_rules_hold()
