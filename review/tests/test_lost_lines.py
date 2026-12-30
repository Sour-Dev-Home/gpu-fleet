"""Lost lines (ADR 0151): what the scene page is told, and the shut Pass 2 step. Invented lines only."""

import html
import json
import re

import pytest
from fleet_review import pipeline, pipeline_state
from fleet_review.runner import Runner
from fleet_review.sources import load_scenes
from test_pipeline import Spawn, facts_at, make

S = "ch1-s002"  # 10 to 30 s; the preview window is 0 to 60 s


def line(scene, t, end, score=0.9, order=1):
    return {
        "scene": scene,
        "event": "demo",
        "order": order,
        "t": t,
        "end": end,
        "score": score,
    }


def write_lines(data, *lines):
    (data / "ch1" / "lines.json").write_text(json.dumps({"lines": list(lines)}), encoding="utf-8")


def sent(client, scene=S):
    page = client.get(f"/scene/{scene}")
    assert page.status_code == 200
    found = re.search(r"data-lines='([^']*)'", page.text)
    return json.loads(html.unescape(found[1])), page.text


def test_the_scene_page_gets_the_strong_lines_that_could_be_lost_or_covered(client, data):
    write_lines(
        data,
        line(S, 14.0, 15.0, 0.8, order=1),
        line(S, 200.0, 201.0, order=2),  # its own, however far
        line("ch1-s003", 37.0, 38.0, order=3),  # another's, inside the window
        line("ch1-s003", 100.0, 101.0, order=4),  # no border here can reach it
        line(S, 16.0, 17.0, 0.79, order=5),  # weak
        line(S, None, None, order=6),
    )
    got, page = sent(client)
    assert got == [
        [S, 14.0, 15.0, "demo:1"],
        [S, 200.0, 201.0, "demo:2"],
        ["ch1-s003", 37.0, 38.0, "demo:3"],
    ]
    assert "<div id=lost" in page


def test_a_dropped_scene_s_lines_are_not_warned_about(client, data):
    write_lines(data, line("ch1-s003", 37.0, 38.0))
    assert client.post("/api/scene/ch1-s003/drop", json={"on": True}).status_code == 200
    assert sent(client)[0] == []


def test_a_missing_lines_file_warns_about_nothing(client):
    got, page = sent(client)
    assert got == [] and "lost lines are not checked" not in page


@pytest.mark.parametrize("text", ["{", '{"lines": 3}', '{"lines": [{"scene": "x", "t": "soon"}]}'])
def test_an_unreadable_lines_file_says_so_and_the_page_still_opens(client, data, text):
    (data / "ch1" / "lines.json").write_text(text, encoding="utf-8")
    got, page = sent(client)
    assert got == [] and "lines.json cannot be read: lost lines are not checked." in page


def pass2(data, store):
    return pipeline_state.facts(data, "ch1", store, Runner(data, env={}), lambda s: False)["pass2"]


def move(store, data, end):
    sha = next(s for s in load_scenes(data, store) if s.scene == S).sha256
    store.add(S, "border.end", "set", end, based_on=sha)


def test_a_strong_line_outside_shuts_pass_2_and_names_the_scene(data, store):
    write_lines(data, line(S, 27.0, 29.0))
    assert pass2(data, store).shut is None
    move(store, data, 25.0)
    assert pass2(data, store).shut == {"scene": S, "why": "has 1 line outside its borders."}


def test_the_reason_counts_lines_and_the_other_scenes(data, store):
    write_lines(
        data,
        line(S, 9.0, 11.0, order=1),
        line(S, 31.0, 32.0, order=2),
        line("ch1-s003", 29.0, 31.0, order=3),
    )
    assert pass2(data, store).shut == {
        "scene": S,
        "why": "has 2 lines outside its borders, and 1 more scene has.",
    }


@pytest.mark.parametrize(
    ("t", "end", "score"),
    [(25.0, 30.0, 0.9), (29.0, 30.0004, 0.9), (9.9996, 12.0, 0.9), (40.0, 41.0, 0.79)],
)
def test_a_line_on_a_border_or_a_weak_one_outside_does_not_shut_it(data, store, t, end, score):
    write_lines(data, line(S, t, end, score))
    assert pass2(data, store).shut is None


def test_a_scene_already_written_does_not_shut_it(data, store):
    write_lines(data, line(S, 40.0, 41.0))
    assert pass2(data, store).shut
    doc = {"schema": "pass2-v2", "scene": S, "producer": "hand"}
    (data / S).mkdir()
    (data / S / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")
    got = pass2(data, store)
    assert got.shut is None


def test_an_unreadable_lines_file_shuts_it_with_that_reason(data, store):
    (data / "ch1" / "lines.json").write_text("{", encoding="utf-8")
    assert pass2(data, store).shut == {
        "scene": None,
        "why": "lines.json cannot be read: run Find scenes again.",
    }


def test_a_shut_step_cannot_start_and_its_row_says_why(tmp_path):
    shut = {"scene": S, "why": "has 1 line outside its borders."}
    r, spawn = make(
        tmp_path, facts_at("pass2", pass2=pipeline_state.Fact(0, 1, shut=shut)), Spawn()
    )
    got = next(s for s in r.snapshot("ch1")["steps"] if s["key"] == "pass2")
    assert got["status"] == "ready" and got["shut"] == shut
    with pytest.raises(pipeline.NotReady, match="ch1-s002 has 1 line outside its borders"):
        r.start("ch1", "pass2")
    assert spawn.calls == []
