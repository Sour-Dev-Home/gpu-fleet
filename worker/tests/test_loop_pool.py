"""ADR 0130: one worker runs several agent jobs at once, each with its own lease and heartbeat thread, while its
admission says there is room; a stop waits for all of them; a given-back lease is not a failure."""

import threading
import time
from pathlib import Path

from fakes import FakeBroker, FakeClock, FakeStore, declares
from fleet_worker.agent.admission import AGENT_TREE_MB, Admission
from fleet_worker.agent.profile import Profile
from fleet_worker.backoff import Backoff
from fleet_worker.loop import JobFailed, LeaseLost, ReleaseLease, ResultRejected, Worker
from fleet_worker.protocol import Job, Lease

WAIT = 10.0  # a test never waits this long unless something is wrong


def job(n: int) -> Job:
    return Job(f"j{n}", f"{n:064x}", "m", "p-v1")


def lease_for(n: int, clock) -> Lease:
    return Lease(job=job(n), lease_token=f"t{n}", ttl_seconds=60.0, received_at=clock())


class Pool:
    """A worker over a FakeBroker with `n` queued leases, and a runner that the test controls."""

    def __init__(self, runner, n=2, max_jobs=3, free_mb=10**6, profiles=None):
        self.clock, self.store = FakeClock(), FakeStore()
        self.broker = FakeBroker(
            [lease_for(i, self.clock) for i in range(1, n + 1)], self.store, self.clock
        )
        self.free = [free_mb]
        profiles = (
            profiles
            if profiles is not None
            else {"demo": Profile("demo", Path("r"), Path("w"), Path("c"))}
        )
        self.admission = Admission(lambda: profiles, max_jobs=max_jobs, reserve_mb=0,
                                   free=lambda: self.free[0], costs={}, machine="m")  # fmt: skip
        runner.admission = self.admission
        self.worker = Worker(self.broker, self.store, declares(runner, "p-v1"), self.clock,
                             heartbeat_poll_seconds=0.01)  # fmt: skip
        self.outcomes: list = []
        self.stop = threading.Event()
        self.sleeps = 0

    def sleep(self, seconds):
        self.sleeps += 1
        self.clock.advance(seconds)
        time.sleep(0.005)  # let the job threads run

    def run(self, should_stop=None, backoff=None):
        self.worker.run(
            should_stop=should_stop or self.stop.is_set,
            sleep=self.sleep,
            backoff=backoff or Backoff(rng=lambda: 0.0),
            on_outcome=self.outcomes.append,
        )


def until(cond, what="condition"):
    deadline = time.monotonic() + WAIT
    while not cond():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.005)


def test_two_jobs_run_at_the_same_time_each_on_its_own_lease():
    both = threading.Barrier(2, timeout=WAIT)  # neither returns until both are running
    seen = {}

    def runner(j, keepalive):
        seen[j.job_id] = threading.current_thread().name
        both.wait()
        return b"done " + j.job_id.encode()

    p = Pool(runner, n=2)
    stopper = threading.Thread(
        target=lambda: (until(lambda: len(p.broker.completed) == 2), p.stop.set())
    )
    stopper.start()
    p.run()
    stopper.join()
    assert sorted(lease.job.job_id for lease, _ in p.broker.completed) == ["j1", "j2"]
    assert {lease.lease_token for lease, _ in p.broker.completed} == {
        "t1",
        "t2",
    }  # their own leases
    assert len(set(seen.values())) == 2  # on two threads
    assert p.outcomes.count("ran") == 2


def test_each_job_keeps_its_own_lease_alive():
    release = threading.Event()

    def runner(j, keepalive):
        release.wait(WAIT)
        return b"x"

    p = Pool(runner, n=2)
    t = threading.Thread(target=p.run)
    t.start()
    until(lambda: p.admission.running() == 2, "two running")
    p.clock.advance(50)  # past two thirds of a 60 s lease: both are due
    until(lambda: {h.job.job_id for h in p.broker.heartbeats} == {"j1", "j2"}, "both heartbeats")
    release.set()
    until(lambda: len(p.broker.completed) == 2)
    p.stop.set()
    t.join(WAIT)
    assert not t.is_alive()


def test_it_holds_while_memory_is_short_and_leases_when_there_is_room():
    release = threading.Event()
    p = Pool(lambda j, k: release.wait(WAIT) and b"x", n=1, free_mb=0)  # needs 250 MB, none free
    t = threading.Thread(target=p.run)
    t.start()
    until(lambda: p.sleeps >= 3, "three polls")
    assert len(p.broker.leases) == 1 and p.admission.running() == 0  # nothing leased while holding
    p.free[0] = AGENT_TREE_MB
    until(lambda: p.admission.running() == 1, "the lease")
    release.set()
    until(lambda: len(p.broker.completed) == 1)
    p.stop.set()
    t.join(WAIT)


def test_the_ceiling_holds_whatever_the_memory():
    release = threading.Event()
    started = []

    def runner(j, keepalive):
        started.append(j.job_id)
        release.wait(WAIT)
        return b"x"

    p = Pool(runner, n=3, max_jobs=2)
    t = threading.Thread(target=p.run)
    t.start()
    until(lambda: len(started) == 2, "two started")
    sleeps = p.sleeps
    until(lambda: p.sleeps >= sleeps + 3, "more polls")
    assert len(started) == 2 and len(p.broker.leases) == 1  # the third waits in the queue
    release.set()
    until(lambda: len(started) == 3, "the third once a slot is free")
    until(lambda: len(p.broker.completed) == 3)
    p.stop.set()
    t.join(WAIT)


def test_an_unreached_peak_is_counted_and_dropped_once_the_checks_ran():
    need = AGENT_TREE_MB
    release = threading.Event()
    p = Pool(
        lambda j, k: release.wait(WAIT) and b"x", n=2, free_mb=need + need // 2
    )  # room for 1.5 jobs
    t = threading.Thread(target=p.run)
    t.start()
    until(lambda: p.admission.running() == 1, "the first job")
    sleeps = p.sleeps
    until(lambda: p.sleeps >= sleeps + 3, "polls while its peak is unreached")
    assert len(p.broker.leases) == 1  # the second is held: the first's cost still counts
    p.admission.reached("j1")  # its hand-back checks ran: free memory shows it now
    until(lambda: p.admission.running() == 2, "the second job")
    release.set()
    until(lambda: len(p.broker.completed) == 2)
    p.stop.set()
    t.join(WAIT)


def test_a_stop_takes_no_new_lease_and_waits_for_every_running_job():
    release = threading.Event()
    started = []

    def runner(j, keepalive):
        started.append(j.job_id)
        release.wait(WAIT)
        return b"x"

    p = Pool(runner, n=3, max_jobs=2)
    t = threading.Thread(target=p.run)
    t.start()
    until(lambda: len(started) == 2, "two running")
    p.stop.set()  # Ctrl+C
    time.sleep(0.3)
    assert t.is_alive()  # it is waiting for both
    assert p.broker.completed == []
    release.set()
    t.join(WAIT)
    assert not t.is_alive()
    assert sorted(lease.job.job_id for lease, _ in p.broker.completed) == ["j1", "j2"]
    assert len(p.broker.leases) == 1  # the third was never leased


def test_a_given_back_lease_is_released_and_is_neither_an_outcome_nor_a_failure():
    calls = []

    def runner(j, keepalive):
        calls.append(j.job_id)
        if j.job_id == "j1":
            raise ReleaseLease()
        return b"x"

    p = Pool(runner, n=2, max_jobs=1)
    t = threading.Thread(target=p.run)
    t.start()
    until(
        lambda: len(p.broker.completed) == 1 and len(p.broker.released) == 1,
        "release and completion",
    )
    p.stop.set()
    t.join(WAIT)
    assert [lease.job.job_id for lease in p.broker.released] == ["j1"]
    assert p.broker.failed == []
    assert p.outcomes.count("ran") == 1 and "failed" not in p.outcomes


def test_a_failed_job_is_reported_and_the_others_carry_on():
    def runner(j, keepalive):
        if j.job_id == "j1":
            raise JobFailed("model_error", "boom", retryable=True)
        return b"x"

    p = Pool(runner, n=2)
    t = threading.Thread(target=p.run)
    t.start()
    until(lambda: len(p.broker.completed) == 1 and len(p.broker.failed) == 1, "both ended")
    p.stop.set()
    t.join(WAIT)
    assert p.broker.failed[0][1:] == ("model_error", "boom", True)
    assert "failed" in p.outcomes and "ran" in p.outcomes


def test_a_lost_lease_does_not_stop_the_other_job():
    def runner(j, keepalive):
        if j.job_id == "j1":
            raise LeaseLost("j1")
        return b"x"

    p = Pool(runner, n=2)
    t = threading.Thread(target=p.run)
    t.start()
    until(lambda: len(p.broker.completed) == 1, "the other job")
    p.stop.set()
    t.join(WAIT)
    assert not t.is_alive()


def test_a_fatal_error_stops_leasing_lets_the_other_job_finish_and_is_raised():
    gate = threading.Event()

    def runner(j, keepalive):
        if j.job_id == "j1":
            raise ResultRejected("j1")
        gate.wait(WAIT)
        return b"x"

    p = Pool(runner, n=2)
    errors = []
    t = threading.Thread(target=lambda: _capture(p, errors))
    t.start()
    until(lambda: p.admission.running() >= 1, "running")
    time.sleep(0.2)
    assert t.is_alive()  # waiting for j2
    gate.set()
    t.join(WAIT)
    assert len(errors) == 1 and isinstance(errors[0], ResultRejected)
    assert [lease.job.job_id for lease, _ in p.broker.completed] == ["j2"]


def _capture(p, errors):
    try:
        p.run()
    except BaseException as e:  # noqa: BLE001
        errors.append(e)


def test_the_admission_forgets_every_finished_job():
    p = Pool(lambda j, k: b"x", n=2)
    t = threading.Thread(target=p.run)
    t.start()
    until(lambda: len(p.broker.completed) == 2)
    p.stop.set()
    t.join(WAIT)
    assert (p.admission.running(), p.admission.unreached_mb()) == (0, 0)


def test_a_runner_without_admission_keeps_one_job_at_a_time():
    clock, store = FakeClock(), FakeStore()
    broker = FakeBroker([lease_for(1, clock), lease_for(2, clock)], store, clock)
    active, peak = [0], [0]

    def runner(j, keepalive):
        active[0] += 1
        peak[0] = max(peak[0], active[0])
        active[0] -= 1
        return b"x"

    w = Worker(broker, store, declares(runner, "p-v1"), clock)
    stop = iter([False, False, False, True])
    w.run(should_stop=lambda: next(stop), sleep=lambda s: None)
    assert len(broker.completed) == 2 and peak[0] == 1


def test_the_worker_without_a_profile_still_predicts_the_agent_tree():
    p = Pool(lambda j, k: b"x", n=1, profiles={})
    assert p.admission.next_peak_mb() == AGENT_TREE_MB
