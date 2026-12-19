"""One worker, several job kinds (ADR 0094). The worker declares the union of its runners' prompt versions and
models, and each leased job goes to the runner that implements its prompt version (Worker._target reads route()).
Two runners may not claim one prompt version: the prompt version is part of the result key, so only one runner
may write results under it."""

from collections.abc import Callable, Sequence

from .loop import Runner
from .protocol import Job


class MultiRunner:
    def __init__(self, runners: Sequence[Runner]) -> None:
        if not runners:
            raise ValueError("a MultiRunner needs at least one runner")
        by_version: dict[str, Runner] = {}
        for r in runners:
            for v in r.prompt_versions:
                if v in by_version:
                    raise ValueError(f"two runners implement prompt version {v!r}")
                by_version[v] = r
        self._by_version = by_version
        self.runners = tuple(runners)
        self.prompt_versions = frozenset(by_version)
        self.models = frozenset().union(*(r.models for r in runners))
        # what the runners hold while they work (ADR 0117), sent with every lease request
        self.holds = frozenset().union(*(getattr(r, "holds", frozenset()) for r in runners))
        self.__name__ = "+".join(getattr(r, "__name__", "runner") for r in runners)

    def route(self, job: Job) -> Runner:
        """The runner for this job. Worker.process() has already refused a prompt version outside the union."""
        return self._by_version[job.prompt_version]

    def __call__(self, job: Job, keepalive: Callable[[], None], /, **kwargs) -> bytes:
        return self.route(job)(job, keepalive, **kwargs)
