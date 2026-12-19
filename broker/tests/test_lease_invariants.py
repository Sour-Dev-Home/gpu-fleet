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

            # 3. The per-token cap holds (w3 has max_leases=1).
            held = [r["job_id"] for r in live if r["leased_by"] == "w3"]
            assert len(held) <= 1, f"w3 holds {held}"

            # 4. Final states stay final.
            for r in rows:
                if r["job_id"] in self.final:
                    assert r["state"] == self.final[r["job_id"]], (
                        f"{r['job_id']} left {self.final[r['job_id']]}"
                    )
                elif r["state"] in FINAL:
                    self.final[r["job_id"]] = r["state"]

    return LeaseMachine


def test_lease_invariants_hold_under_generated_sequences(db_url):
    store = make_store(db_url)
    run_state_machine_as_test(
        lambda: make_machine(store)(),
        settings=settings(max_examples=150, stateful_step_count=15, deadline=None),
    )


def test_late_heartbeat_story_keeps_the_invariants(db_url):
    """The sequence the property search found after Task 2's review, replayed exactly: w1 leases a1, the lease expires,
    w2 leases a1's group-mate a2, then w1's late heartbeat must not bring a1 back. Random search finds this in about
    half its runs; this keeps the guard in every run."""
    machine = make_machine(make_store(db_url))()
    machine.setup()
    first = machine.claim("w1")
    machine.advance(61)
    machine.claim("w2")
    machine.heartbeat(first)
    machine.lease_rules_hold()
