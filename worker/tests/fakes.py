"""In-memory stand-ins for the broker, the result store and the clock."""

from dataclasses import replace

from fleet_worker.loop import LeaseLost
from fleet_worker.protocol import Lease


def declares(runner, *prompt_versions: str, models=("test-model",)):
    """Give a test runner (often a lambda) the prompt versions and models Worker requires it to
    declare. The in-memory broker doesn't filter by model, so the name only has to exist."""
    runner.prompt_versions = frozenset(prompt_versions)
    runner.models = frozenset(models)
    return runner


class FakeClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeStore:
    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self.puts = 0

    def exists(self, key: str) -> bool:
        return key in self.data

    def put(self, key: str, data: bytes) -> None:
        self.puts += 1
        self.data[key] = data


class FakeBroker:
    def __init__(self, leases: list[Lease], store: FakeStore, clock: FakeClock) -> None:
        self.leases = list(leases)
        self.store = store
        self.clock = clock
        self.heartbeats: list[Lease] = []
        self.completed: list[tuple[Lease, str]] = []
        self.refuse_heartbeats = False
        self.failed: list[tuple[Lease, str, str, bool]] = []
        self.refuse_fail = False
        self.released: list[Lease] = []  # ADR 0130: leases given back without a fault

    def release(self, lease: Lease) -> None:
        self.released.append(lease)

    def fail(self, lease: Lease, reason: str, detail: str, retryable: bool) -> None:
        if self.refuse_fail:
            raise LeaseLost(lease.job.job_id)
        self.failed.append((lease, reason, detail, retryable))

    def lease(self) -> Lease | None:
        return self.leases.pop(0) if self.leases else None

    def heartbeat(self, lease: Lease) -> Lease:
        self.heartbeats.append(lease)
        if self.refuse_heartbeats:
            raise LeaseLost(lease.job.job_id)
        return replace(lease, received_at=self.clock(), lease_token=lease.lease_token + "+")

    def complete(self, lease: Lease, result_key: str) -> None:
        # A real broker can't see S3 this directly, but the rule is the same: never mark
        # a job done whose result isn't stored yet.
        assert self.store.exists(result_key), "completed before the result was stored"
        self.completed.append((lease, result_key))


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
