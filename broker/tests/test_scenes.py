"""scene and shot (phase 9b, Q158, ADR 0039): ordering metadata on a job, set by POST /jobs, never part of
the result key, and counted per scene in the batch view."""

import pytest
from fleet_broker.addressing import result_key
from fleet_broker.store import SCENE_LIST_LIMIT, result_key_for
from test_batches import NOW, VIEWER, as_, job, make, seed
from tokens import ADMIN


def post(app, **over):
    return as_(app, ADMIN).post("/jobs", json=job(**over))


@pytest.mark.parametrize("scene", ["ch1-s007", "a", "0", "s" * 63, "ch1-s007-b"])
def test_a_valid_scene_and_shot_are_stored(db_url, scene):
    app, store, _ = make(db_url)
    assert post(app, scene=scene, shot=0).status_code == 201
    row = store.get("j")
    assert (row["scene"], row["shot"]) == (scene, 0)


@pytest.mark.parametrize("data_class", ["footage", "derived", "open"])
def test_scene_and_shot_are_accepted_for_every_data_class(db_url, data_class):
    app, store, _ = make(db_url)
    assert post(app, data_class=data_class, scene="ch1-s007", shot=9999).status_code == 201
    assert (store.get("j")["scene"], store.get("j")["shot"]) == ("ch1-s007", 9999)


@pytest.mark.parametrize(
    "scene", ["", "Ch1", "-a", "a b", "a_b", "s" * 64, "Chapter 1: The Gate", "a/b", "a\n"]
)
def test_an_invalid_scene_is_a_422_and_stores_nothing(db_url, scene):
    app, store, _ = make(db_url)
    assert post(app, scene=scene).status_code == 422
    assert store.get("j") is None


@pytest.mark.parametrize("shot", [-1, 10000, "3", 1.5, True, "x"])
def test_an_invalid_shot_is_a_422_and_stores_nothing(db_url, shot):
    app, store, _ = make(db_url)
    assert post(app, shot=shot).status_code == 422
    assert store.get("j") is None


def test_a_job_without_scene_or_shot_has_none(db_url):
    app, store, _ = make(db_url)
    assert post(app).status_code == 201
    row = store.get("j")
    assert (row["scene"], row["shot"]) == (None, None)


def test_scene_and_shot_are_not_part_of_the_result_key(db_url):
    app, store, _ = make(db_url)
    post(app, job_id="a", scene="ch1-s001", shot=1)
    post(app, job_id="b", scene="ch9-s999", shot=2)
    post(app, job_id="c")
    keys = {result_key_for(store.get(j)) for j in "abc"}
    assert keys == {result_key("a" * 64, "m", "v1", None)}


def test_the_first_enqueue_keeps_its_scene_and_shot(db_url):
    app, store, _ = make(db_url)
    post(app, scene="ch1-s001", shot=1)
    post(app, scene="ch2-s002", shot=2)
    row = store.get("j")
    assert (row["scene"], row["shot"]) == ("ch1-s001", 1)


def scenes(app, batch="b1"):
    r = as_(app, VIEWER).get(f"/batches/{batch}")
    assert r.status_code == 200, r.text
    return r.json()["scenes"]


def test_the_batch_view_counts_done_over_total_per_scene(db_url):
    app, store, _ = make(db_url)
    seed(store, "a1", state="done", done_by="alpha", done_at=NOW - 5, scene="ch1-s002")
    seed(store, "a2", state="done", done_by="alpha", done_at=NOW - 5, scene="ch1-s002")
    seed(store, "a3", state="queued", attempts=0, scene="ch1-s002")
    seed(store, "b1", state="dead", scene="ch1-s001")
    seed(store, "b2", state="cancelled", attempts=0, scene="ch1-s001")
    seed(store, "plain", state="done", done_by="alpha", done_at=NOW - 5)  # no scene: not counted
    seed(store, "other", state="done", batch="other", done_by="alpha", scene="ch1-s002")
    assert scenes(app) == [
        {"scene": "ch1-s001", "done": 0, "total": 2},
        {"scene": "ch1-s002", "done": 2, "total": 3},
    ]


def test_a_batch_without_scenes_has_an_empty_list(db_url):
    app, store, _ = make(db_url)
    seed(store, "a", state="queued", attempts=0)
    assert scenes(app) == []


def test_scene_counts_respect_the_viewers_clearance(db_url):
    app, store, _ = make(db_url)  # the viewer may see open and derived, not footage
    seed(store, "o", state="done", done_by="alpha", done_at=NOW - 5, scene="ch1-s001")
    seed(store, "f1", state="queued", attempts=0, data_class="footage", scene="ch1-s001")
    seed(store, "f2", state="queued", attempts=0, data_class="footage", scene="ch1-s009")
    assert scenes(app) == [{"scene": "ch1-s001", "done": 1, "total": 1}]


def test_at_most_200_scenes_are_listed(db_url):
    app, store, _ = make(db_url)
    assert SCENE_LIST_LIMIT == 200
    with store.pool.connection() as conn:
        conn.execute(
            "INSERT INTO jobs (job_id, input_sha256, model, prompt_version, data_class, batch,"
            " scene) SELECT 'j' || i, 'a', 'm', 'v1', 'open', 'b1', 'sc-' || lpad(i::text, 3, '0')"
            " FROM generate_series(1, 205) AS i"
        )
    listed = scenes(app)
    assert len(listed) == 200
    assert listed[0]["scene"] == "sc-001" and listed[-1]["scene"] == "sc-200"
