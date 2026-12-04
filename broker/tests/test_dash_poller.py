"""fleet-dash's broker polling (ADR 0057): a pair of answers, the last good pair kept, error kinds only."""

import threading

import pytest
from fleet_broker.dash.poller import Poller, error_kind

D1 = {"batch": "b1", "total": 1, "as_of": 1.0}
T1 = {"batch": "b1", "jobs": [], "truncated": False}
D2 = {"batch": "b1", "total": 2, "as_of": 2.0}
T2 = {"batch": "b1", "jobs": [{"scene": "s"}], "truncated": False}


class Fake:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.paths = []

    def __call__(self, path):
        self.paths.append(path)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_a_good_poll_keeps_the_pair():
    fake = Fake((200, D1), (200, T1))
    p = Poller("b1", fake, clock=lambda: 10.0)
    p.poll_once()
    assert p.latest() == (D1, T1, 10.0, None)
    assert fake.paths == ["/batches/b1", "/batches/b1/timeline"]


def test_failure_keeps_the_last_good_pair():
    t = [10.0]
    p = Poller("b1", Fake((200, D1), (200, T1), (0, None)), clock=lambda: t[0])
    p.poll_once()
    t[0] = 20.0
    p.poll_once()
    assert p.latest() == (D1, T1, 10.0, "unreachable")


def test_a_half_failed_poll_keeps_the_previous_pair():
    p = Poller("b1", Fake((200, D1), (200, T1), (200, D2), (503, None)), clock=lambda: 1.0)
    p.poll_once()
    p.poll_once()
    assert p.latest()[:2] == (D1, T1)


def test_a_recovered_poll_clears_the_error():
    p = Poller("b1", Fake((401, None), (200, D2), (200, T2)), clock=lambda: 5.0)
    p.poll_once()
    assert p.latest() == (None, None, None, "token_refused")
    p.poll_once()
    assert p.latest() == (D2, T2, 5.0, None)


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, "token_refused"), (403, "token_refused"), (404, "no_batch"), (0, "unreachable"),
     (429, "unreachable"), (503, "unreachable"), (400, "bad_answer"), (302, "bad_answer")],
)  # fmt: skip
def test_error_kinds(status, kind):
    assert error_kind(status) == kind


@pytest.mark.parametrize(
    "answers",
    [
        ((200, ["not", "a", "dict"]),),
        ((200, D1), (200, {"jobs": "nope"})),
        ((200, D1), (200, {"jobs": [1, 2]})),
        (ValueError("the request could not be sent"),),
    ],
)
def test_bad_answers_store_nothing(answers):
    p = Poller("b1", Fake(*answers))
    p.poll_once()
    assert p.latest() == (None, None, None, "bad_answer")


def test_an_unexpected_transport_error_is_unreachable():
    p = Poller("b1", Fake(OSError("connection reset")))
    p.poll_once()
    assert p.latest()[3] == "unreachable"


def test_run_forever_stops_on_the_event():
    stop = threading.Event()
    calls = []

    def fetch(path):
        calls.append(path)
        if len(calls) == 2:
            stop.set()
        return 200, (T1 if path.endswith("/timeline") else D1)

    Poller("b1", fetch).run_forever(stop, interval=0)
    assert len(calls) == 2
