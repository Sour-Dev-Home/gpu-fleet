"""The queue over HTTP (ADR 0092): stages, skips, leftover and describe-again items, progress."""

import os
import time

import pytest
from conftest import BASE, PORT, TOKEN
from fastapi.testclient import TestClient
from fleet_review import runner as R
from fleet_review.app import create_app
from fleet_review.media import Media
from fleet_review.sources import load_scenes

FIELDS = {"scene", "panel", "stage", "reason", "url", "kind", "skipped", "key"}


def sha_of(data, store, scene):
    return next(s for s in load_scenes(data, store) if s.scene == scene).sha256


def queue(client):
    r = client.get("/api/queue")
    assert r.status_code == 200
    return r.json()


def skip(client, k, on=True):
    return client.post("/api/queue/skip", json={"key": k, "on": on})


def test_items_carry_stage_and_kind_and_no_rank(client):
    q = queue(client)
    assert q and all(set(i) == FIELDS for i in q)
    assert [(i["scene"], i["stage"], i["kind"]) for i in q] == [
        ("ch1-s001", 2, "new"),
        ("ch1-s002", 2, "new"),
        ("ch1-s003", 2, "low"),
    ]


def test_items_carry_their_skip_key(client, data, store):
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))
    q = queue(client)
    assert all(i["key"] == [i["panel"], i["scene"], i["url"] or ""] for i in q)
    assert ["borders", "ch1-s001", ""] in [i["key"] for i in q]
    assert ["leftover", "ch1-s002", "/leftover/ch1/25.000-30.000"] in [i["key"] for i in q]
    (lo,) = [i for i in q if i["panel"] == "leftover"]
    assert skip(client, lo["key"]).status_code == 200  # the key as served is the key the skip takes


def test_skip_sends_an_item_to_the_end_of_its_stage_and_back(client):
    k = ["borders", "ch1-s001", ""]
    r = skip(client, k)
    assert r.status_code == 200 and r.json() == {"skipped": True}
    q = queue(client)
    assert [(i["scene"], i["skipped"]) for i in q] == [
        ("ch1-s002", False),
        ("ch1-s003", False),
        ("ch1-s001", True),
    ]
    r = skip(client, k, on=False)
    assert r.status_code == 200 and r.json() == {"skipped": False}
    assert [i["scene"] for i in queue(client)] == ["ch1-s001", "ch1-s002", "ch1-s003"]


@pytest.mark.parametrize(
    "body",
    [
        {"key": ["borders", "ch1-s009", ""], "on": True},  # not in the queue
        {"key": ["borders", "ch1-s001", ""], "on": False},  # never skipped
        {"key": ["borders", "ch1-s001"], "on": True},
        {"key": ["borders", "ch1-s001", None], "on": True},
        {"key": "borders", "on": True},
        {"key": ["borders", "ch1-s001", ""], "on": "yes"},
        {"key": ["borders", "ch1-s001", ""]},
    ],
)
def test_a_bad_skip_is_400(client, body):
    assert client.post("/api/queue/skip", json=body).status_code == 400
    assert not any(i["skipped"] for i in queue(client))


def test_a_file_problem_cannot_be_skipped(client, data):
    (data / "ch1" / "bible.draft.json").write_text("{not json", encoding="utf-8")
    (p,) = [i for i in queue(client) if i["stage"] == 0]
    assert skip(client, [p["panel"], p["scene"], p["url"]]).status_code == 400


def test_next_honours_a_skip(client):
    assert skip(client, ["borders", "ch1-s001", ""]).status_code == 200
    r = client.get("/next", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/scene/ch1-s002#borders"


def test_next_passes_over_a_file_problem(client, data):
    (data / "ch1" / "bible.draft.json").write_text("{not json", encoding="utf-8")
    q = queue(client)
    assert (q[0]["stage"], q[0]["kind"], q[0]["panel"]) == (0, "problem", "bible")
    assert q[0]["reason"].startswith("Can't read: bible.draft.json does not parse")
    r = client.get("/next", follow_redirects=False)
    assert r.headers["location"] == "/scene/ch1-s001#borders"


def test_a_skip_ends_when_the_item_leaves_the_queue(client, data, store):
    assert skip(client, ["borders", "ch1-s001", ""]).status_code == 200
    for k, v in (("start", 0.0), ("end", 10.0)):
        store.add("ch1-s001", f"border.{k}", "confirm", v, based_on=sha_of(data, store, "ch1-s001"))
    queue(client)  # ch1-s001 has left the queue: its skip is forgotten
    store.add(
        "ch1-s001", "border.end", "set", 9.0, based_on="an older segmenter run"
    )  # back, stale
    (i,) = [i for i in queue(client) if i["scene"] == "ch1-s001"]
    assert not i["skipped"]


def test_a_leftover_item(client, data, store):
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))
    (i,) = [i for i in queue(client) if i["panel"] == "leftover"]
    assert i == {
        "scene": "ch1-s002",
        "panel": "leftover",
        "stage": 3,
        "reason": "5 s after ch1-s002 are in no scene.",
        "url": "/leftover/ch1/25.000-30.000",
        "kind": "leftover",
        "skipped": False,
        "key": ["leftover", "ch1-s002", "/leftover/ch1/25.000-30.000"],
    }


def test_leftover_before_the_first_scene_sorts(client, data, store):
    store.add("ch1-s001", "border.start", "set", 4.0, based_on=sha_of(data, store, "ch1-s001"))
    q = queue(client)
    (i,) = [i for i in q if i["panel"] == "leftover"]
    assert (i["scene"], i["reason"]) == ("ch1-s001", "4 s before ch1-s001 are in no scene.")
    assert q[-1] == i


class FakeRunner:
    """Only what the queue asks of a runner: its job types and each one's state."""

    def __init__(self, state="done"):
        self.types = {"pass1": R.TYPES["pass1"]}
        self.state = state

    def snapshot(self, scene, type_name):
        return {"type": type_name, "state": self.state}

    def close(self):
        pass


def runner_client(data, store, runner):
    app = create_app(
        data, TOKEN, PORT, store=store, media=Media(data, run=lambda argv: None), runner=runner
    )
    c = TestClient(app, base_url=BASE, raise_server_exceptions=False)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    return c


def confirm_s002_by_a_join(client, data, store):
    sha = sha_of(data, store, "ch1-s002")
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha)
    store.add("ch1-s002", "border.start", "confirm", 10.0, based_on=sha)
    r = client.post("/api/leftover/ch1/25.000-30.000", json={"action": "before"})
    assert r.status_code == 200
    return r.json()["recorded"][0]


def results(data, age):
    folder = data / "ch1-s002" / "pass1"
    folder.mkdir(parents=True)
    f = folder / "x.json"
    f.write_text("{}", encoding="utf-8")
    t = time.time() + age
    os.utime(f, (t, t))
    return f


def run_items(client):
    return [i for i in queue(client) if i["panel"] == "run-pass1"]


def test_not_run_sentence(data, store):
    c = runner_client(data, store, FakeRunner("none"))
    for k, v in (("start", 10.0), ("end", 30.0)):
        store.add("ch1-s002", f"border.{k}", "confirm", v, based_on=sha_of(data, store, "ch1-s002"))
    (i,) = run_items(c)
    assert (i["scene"], i["stage"], i["kind"]) == ("ch1-s002", 4, "not-run")
    assert i["reason"] == "The borders are confirmed; pass 1 has not run on this scene yet."


def test_describe_again_after_a_join(data, store):
    c = runner_client(data, store, FakeRunner("done"))
    f = results(data, -3600)
    join = confirm_s002_by_a_join(c, data, store)
    (i,) = run_items(c)
    assert (i["scene"], i["stage"], i["kind"]) == ("ch1-s002", 4, "not-run")
    assert i["reason"] == "Described before the leftover was joined; pass 1 has to run again."
    t = time.time() + 3600
    os.utime(f, (t, t))  # pass 1 ran again after the join
    assert run_items(c) == []
    os.utime(f, (t - 7200, t - 7200))
    assert len(run_items(c)) == 1
    assert c.post(f"/api/correction/{join}/revert").status_code == 200
    assert run_items(c) == []


def test_a_leftover_scene_whose_video_changed_moves_from_done_to_open(client, data, store):
    from conftest import SCENES, write_borders

    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))
    r = client.post("/api/leftover/ch1/25.000-30.000", json={"action": "scene"})
    assert r.status_code == 200
    before = progress_of(client)
    assert (before.stage_done[3], before.stage_open[2]) == (1, 3)
    (data / "src.mkv").write_bytes(b"other bytes")  # R6: the video changed
    write_borders(data, SCENES)
    after = progress_of(client)
    assert (after.stage_done[3], after.stage_open[2]) == (
        0,
        4,
    )  # ch1-x001 is stale: open in Borders
    assert (after.done, after.total) == (before.done - 1, before.total)


def test_a_stale_join_is_not_counted_done(client, data, store):
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))
    assert (
        client.post("/api/leftover/ch1/25.000-30.000", json={"action": "before"}).status_code == 200
    )
    assert progress_of(client).stage_done[3] == 1
    store.add("ch1-s002", "border.end", "set", 30.0, reason="leftover joined: 25.000-30.000",
              based_on="an older segmenter run")  # fmt: skip
    assert progress_of(client).stage_done[3] == 0


def test_no_describe_again_without_results(data, store):
    c = runner_client(data, store, FakeRunner("done"))
    confirm_s002_by_a_join(c, data, store)
    assert run_items(c) == []


def progress_of(client, chapter="ch1"):
    return client.app.state.queue_progress(chapter)


def test_progress_starts_with_nothing_done(client):
    p = progress_of(client)
    assert (p.done, p.total) == (0, 3) and p.stage_open[2] == 3


def test_a_stale_confirmed_scene_moves_from_done_to_open(client, data, store):
    for k, v in (("start", 0.0), ("end", 10.0)):
        store.add("ch1-s001", f"border.{k}", "confirm", v, based_on=sha_of(data, store, "ch1-s001"))
    p = progress_of(client)
    assert (p.done, p.total, p.stage_done[2], p.stage_open[2]) == (1, 3, 1, 2)
    store.add("ch1-s001", "border.end", "set", 9.0, based_on="an older segmenter run")
    p = progress_of(client)
    assert (p.done, p.total, p.stage_done[2], p.stage_open[2]) == (0, 3, 0, 3)


def test_a_leftover_adds_one_and_its_join_counts_as_done(client, data, store):
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))
    p = progress_of(client)
    assert (p.total, p.stage_open[3], p.stage_done[3]) == (4, 1, 0)
    r = client.post("/api/leftover/ch1/25.000-30.000", json={"action": "before"})
    assert r.status_code == 200
    p = progress_of(client)
    assert (p.stage_open[3], p.stage_done[3]) == (0, 1)


def test_a_leftover_made_a_scene_counts_as_done_and_not_as_a_border(client, data, store):
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))
    r = client.post("/api/leftover/ch1/25.000-30.000", json={"action": "scene"})
    assert r.status_code == 200
    p = progress_of(client)
    assert (p.stage_done[3], p.stage_open[3], p.stage_done[2]) == (1, 0, 0)


def test_describe_progress_counts_done_jobs_but_not_describe_again(data, store):
    c = runner_client(data, store, FakeRunner("done"))
    results(data, -3600)
    for k, v in (("start", 0.0), ("end", 10.0)):
        store.add("ch1-s001", f"border.{k}", "confirm", v, based_on=sha_of(data, store, "ch1-s001"))
    assert progress_of(c).stage_done[4] == 1
    confirm_s002_by_a_join(c, data, store)
    p = progress_of(c)
    assert (p.stage_done[4], p.stage_open[4]) == (1, 1)  # ch1-s001 done; ch1-s002 describes again
