"""`fleet-progress` (ADR 0038) and `fleet-enqueue --batch`, with the HTTP layer replaced."""

import pytest
from fleet_broker import enqueue, progress
from fleet_broker.enqueue import main as enqueue_main
from fleet_broker.progress import main
from tokens import ADMIN

VTOKEN = "viewer-token-0123456789abcdefghijklmnop"
ENV = {"FLEET_VIEWER_TOKEN": VTOKEN, "FLEET_BROKER_URL": "http://127.0.0.1:8000"}
NOW = 1_800_000_000.0


def detail(done=4, queued=2, leased=2, dead=1, cancelled=1, eta=1200.0):
    return {
        "batch": "b1",
        "as_of": NOW,
        "total": done + queued + leased + dead + cancelled,
        "states": {
            "queued": queued,
            "leased": leased,
            "done": done,
            "dead": dead,
            "cancelled": cancelled,
        },
        "data_classes": {"open": 9, "derived": 1},
        "models": {"m": 9, "m2": 1},
        "done_last_15m": 3,
        "rate_per_second": 3 / 900,
        "eta_seconds": eta,
        "workers": [
            {"name": "alpha", "done": 3, "last_activity": NOW - 10},
            {"name": "beta", "done": 1, "last_activity": NOW - 30},
        ],
        "stuck": {
            "retried": 3,
            "dead": [{"job_id": "j9", "attempts": 3, "last_leased_by": "alpha"}],
            "expired_leases": [{"worker": "beta", "jobs": 1}],
        },
    }


class Net:
    """Answers each GET with the next canned (status, body); records the paths asked."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []

    def __call__(self, base_url, token, path, allow_http=False):
        assert token == VTOKEN
        self.asked.append(path)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


@pytest.fixture
def run(monkeypatch, capsys):
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        assert len(sleeps) < 20, "--watch never finished"  # a stuck loop fails, it does not hang

    monkeypatch.setattr(progress, "_sleep", sleep)

    def go(argv, *answers, env=ENV):
        net = Net(*answers)
        monkeypatch.setattr(progress, "fetch", net)
        code = main(argv, env=env)
        out = capsys.readouterr()
        return code, out.out, out.err, net, sleeps

    return go


def test_the_table_shows_states_rate_eta_workers_and_stuck(run):
    code, out, _, net, _ = run(["b1"], (200, detail()))
    assert code == 0 and net.asked == ["/batches/b1"]
    for text in ("b1", "queued", "done", "dead", "cancelled", "alpha", "beta", "j9", "20m00s"):
        assert text in out
    assert "10 jobs" in out
    assert "0.20/min" in out  # 3 in 15 minutes
    assert "3 attempts" in out and "lease expired" in out
    assert "beta holds 1 job with an expired lease" in out


def test_control_characters_from_the_server_never_reach_the_terminal(run):
    body = detail()
    body["workers"][0]["name"] = "al\x1b[2Jpha\x9b"
    body["stuck"]["dead"][0]["job_id"] = "j\x1b]0;x\x07"
    body["batch"] = "b\x1b[31m1"
    _, out, _, _, _ = run(["b1"], (200, body))
    assert not any(c in out for c in "\x1b\x07\x9b")
    assert "al?[2Jpha?" in out and "j?]0;x?" in out
    listing = {"batches": [{"batch": "e\x1b[0m", "total": 1, "last_activity": None,
                            "states": {"queued": 1, "leased": 0, "done": 0, "dead": 0, "cancelled": 0}}]}  # fmt: skip
    _, out, _, _, _ = run([], (200, listing))
    assert "\x1b" not in out and "e?[0m" in out


def test_a_dead_job_prints_its_last_error_through_clean(run):
    body = detail()
    body["stuck"]["dead"][0]["last_error"] = "bad_output: json parse failed at char 412"
    _, out, _, _, _ = run(["b1"], (200, body))
    assert "dead j9: 3 attempts, last held by alpha, failed: bad_output: json parse failed" in out
    assert "bad_output: json parse failed at char 412" in out
    assert "lease expired" not in out  # it died by /fail, not by a lease running out
    body["stuck"]["dead"][0]["last_error"] = "oom: \x1b[2Jframes=8\x9b"
    _, out, _, _, _ = run(["b1"], (200, body))
    assert "\x1b" not in out and "\x9b" not in out and "oom: ?[2Jframes=8?" in out


def test_a_dead_job_without_a_last_error_prints_as_before(run):
    body = detail()
    body["stuck"]["dead"][0]["last_error"] = None
    _, out, _, _, _ = run(["b1"], (200, body))
    assert "dead j9: 3 attempts, last held by alpha, lease expired" in out
    assert "error" not in out
    del body["stuck"]["dead"][0]["last_error"]  # an older broker sends no such field
    _, out, _, _, _ = run(["b1"], (200, body))
    assert "dead j9: 3 attempts" in out


def test_scene_counts_are_printed(run):
    body = detail() | {"scenes": [{"scene": "ch1-s007", "done": 3, "total": 15}]}
    _, out, _, _, _ = run(["b1"], (200, body))
    assert "ch1-s007" in out and "3/15" in out
    body["scenes"][0]["scene"] = "s\x1b[31m"
    _, out, _, _, _ = run(["b1"], (200, body))
    assert "\x1b" not in out
    _, out, _, _, _ = run(["b1"], (200, detail()))  # an older broker sends none
    assert "scene" not in out


def test_an_unknown_eta_prints_as_unknown(run):
    _, out, _, _, _ = run(["b1"], (200, detail(eta=None)))
    assert "ETA unknown" in out


def test_without_a_batch_it_lists_batches(run):
    listing = {
        "batches": [
            {
                "batch": "b1",
                "total": 10,
                "last_activity": NOW - 5,
                "states": {"queued": 2, "leased": 2, "done": 4, "dead": 1, "cancelled": 1},
            },
        ]
    }
    code, out, _, net, _ = run([], (200, listing))
    assert code == 0 and net.asked == ["/batches"]
    assert "b1" in out and "10" in out


def test_an_unknown_batch_exits_1(run):
    code, _, err, _, _ = run(["nope"], (404, {"code": "batch_not_found"}))
    assert code == 1 and "no such batch" in err


def test_a_rejected_token_exits_1_without_echoing_it(run):
    code, out, err, _, _ = run(["b1"], (401, {"detail": "bad or missing viewer token"}))
    assert code == 1 and VTOKEN not in out + err


def test_a_missing_token_is_refused_before_any_request(run):
    code, _, err, net, _ = run(["b1"], (200, detail()), env={})
    assert code == 2 and "FLEET_VIEWER_TOKEN" in err and net.asked == []


def test_a_bad_batch_name_is_refused_before_any_request(run):
    code, _, _, net, _ = run(["Bad_Name"], (200, detail()))
    assert code == 2 and net.asked == []


def test_watch_refreshes_every_10_seconds_and_exits_0_when_finished(run):
    unfinished = detail(done=2, queued=5, leased=1, dead=1, cancelled=1)
    finished = detail(done=7, queued=0, leased=0, dead=2, cancelled=1)
    answers = [(200, unfinished), (200, unfinished), (200, finished)]
    code, _, _, net, sleeps = run(["b1", "--watch"], *answers)
    assert code == 0
    assert net.asked == ["/batches/b1"] * 3
    assert sleeps == [10, 10]  # no sleep after the last one


def test_watch_stops_at_once_when_the_batch_is_already_finished(run):
    code, _, _, net, sleeps = run(["b1", "--watch"], (200, detail(queued=0, leased=0)))
    assert code == 0 and len(net.asked) == 1 and sleeps == []


def test_watch_keeps_going_through_a_transient_error(run):
    finished = detail(queued=0, leased=0)
    code, _, err, net, sleeps = run(["b1", "--watch"], (503, None), (200, finished))
    assert code == 0 and len(net.asked) == 2 and sleeps == [10]
    assert "503" in err


def test_watch_without_a_batch_is_refused(run):
    code, _, _, net, _ = run(["--watch"], (200, {"batches": []}))
    assert code == 2 and net.asked == []


def test_a_viewer_token_is_never_sent_over_plain_http_to_a_remote_host(run):
    env = ENV | {"FLEET_BROKER_URL": "http://broker.example.com"}
    code, _, err, net, _ = run(["b1"], (200, detail()), env=env)
    assert code == 2 and net.asked == [] and VTOKEN not in err
    assert "viewer token" in err and "admin" not in err


# --- fleet-enqueue --batch ---


def posted(monkeypatch, argv):
    jobs = []
    monkeypatch.setattr(
        enqueue, "post_job", lambda url, token, job, allow_http: jobs.append(job) or 201
    )
    assert enqueue_main(argv, env={"FLEET_ADMIN_TOKEN": ADMIN}) == 0
    return jobs


def test_enqueue_batch_is_sent_with_every_job(monkeypatch):
    jobs = posted(monkeypatch, ["--demo", "3", "--data-class", "open", "--batch", "run-1"])
    assert [j["batch"] for j in jobs] == ["run-1"] * 3


def test_enqueue_without_batch_sends_no_batch_field(monkeypatch):
    jobs = posted(monkeypatch, ["--demo", "2", "--run", "x", "--data-class", "open"])
    assert all("batch" not in j for j in jobs)
    assert [j["job_id"] for j in jobs] == ["demo-x-0", "demo-x-1"]  # --run still prefixes the ids


def test_enqueue_run_and_batch_are_independent(monkeypatch):
    jobs = posted(
        monkeypatch, ["--demo", "1", "--run", "r", "--batch", "b", "--data-class", "open"]
    )
    assert jobs[0]["job_id"] == "demo-r-0" and jobs[0]["batch"] == "b"


def test_enqueue_refuses_a_bad_batch_name_before_posting(monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(enqueue, "post_job", lambda *a: sent.append(a) or 201)
    code = enqueue_main(
        ["--demo", "1", "--data-class", "open", "--batch", "Bad_Name"],
        env={"FLEET_ADMIN_TOKEN": ADMIN},
    )
    assert code == 2 and sent == []
    assert "batch" in capsys.readouterr().err


def test_viewer_config_reads_and_checks_the_environment():
    env = {
        "FLEET_VIEWER_TOKEN": "fake\n",
        "FLEET_BROKER_URL": "https://broker.example.test",
    }
    assert progress.viewer_config(env) == ("https://broker.example.test", "fake", False)
    assert progress.viewer_config({"FLEET_VIEWER_TOKEN": "t"}) == (
        "http://127.0.0.1:8000",
        "t",
        False,
    )


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "missing FLEET_VIEWER_TOKEN"),
        ({"FLEET_VIEWER_TOKEN": "a b"}, "FLEET_VIEWER_TOKEN has spaces or control characters"),
        ({"FLEET_VIEWER_TOKEN": "a\x1bb"}, "FLEET_VIEWER_TOKEN has spaces or control characters"),
    ],
)
def test_viewer_config_refuses_a_bad_token(env, message):
    with pytest.raises(ValueError, match=message):
        progress.viewer_config(env)


def test_viewer_config_refuses_plain_http_to_a_remote_host():
    env = {"FLEET_VIEWER_TOKEN": "secret-token", "FLEET_BROKER_URL": "http://broker.example.test"}
    with pytest.raises(ValueError) as e:
        progress.viewer_config(env)
    assert "secret-token" not in str(e.value)
