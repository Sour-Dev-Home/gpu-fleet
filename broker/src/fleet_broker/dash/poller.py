"""fleet-dash serve's broker polling (ADR 0057): every POLL_SECONDS, GET the batch and its timeline with
the viewer token, as a pair; keep the last good pair when a poll fails. Only an error kind leaves this
module (token_refused, no_batch, unreachable, bad_answer), never a status text, URL or token."""

import threading
import time
from collections.abc import Callable

POLL_SECONDS = 5.0
Fetch = Callable[[str], tuple[int, dict | None]]


def error_kind(status: int) -> str:
    if status in (401, 403):
        return "token_refused"
    if status == 404:
        return "no_batch"
    if status in (0, 429) or status >= 500:
        return "unreachable"
    return "bad_answer"


class _Refused(Exception):
    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


class Poller:
    def __init__(self, batch: str, fetch: Fetch, clock: Callable[[], float] = time.time):
        self.batch = batch
        self._fetch = fetch
        self._clock = clock
        self._lock = threading.Lock()
        self._detail: dict | None = None
        self._timeline: dict | None = None
        self._good_at: float | None = None
        self._error: str | None = None

    def _get(self, path: str) -> dict:
        try:
            status, body = self._fetch(path)
        except ValueError:  # progress.fetch: the request could not be sent
            raise _Refused("bad_answer") from None
        except Exception:  # noqa: BLE001  a transport error urllib does not wrap (e.g. IncompleteRead)
            raise _Refused("unreachable") from None
        if status != 200:
            raise _Refused(error_kind(status))
        if not isinstance(body, dict):
            raise _Refused("bad_answer")
        return body

    def poll_once(self) -> None:
        try:
            detail = self._get(f"/batches/{self.batch}")
            tl = self._get(f"/batches/{self.batch}/timeline")
            jobs = tl.get("jobs")
            if not (isinstance(jobs, list) and all(isinstance(j, dict) for j in jobs)):
                raise _Refused("bad_answer")
        except _Refused as e:
            with self._lock:
                self._error = e.kind
            return
        with self._lock:
            self._detail, self._timeline = detail, tl
            self._good_at, self._error = self._clock(), None

    def latest(self) -> tuple[dict | None, dict | None, float | None, str | None]:
        with self._lock:
            return self._detail, self._timeline, self._good_at, self._error

    def run_forever(self, stop: threading.Event, interval: float = POLL_SECONDS) -> None:
        while not stop.is_set():
            self.poll_once()
            stop.wait(interval)
