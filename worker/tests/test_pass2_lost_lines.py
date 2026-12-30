"""Weak lines outside a scene's borders stay out of pass 2's timing (ADR 0151). Invented lines only."""

import json

import pytest
from fleet_worker.pass2 import bundle, claude_writer, config, run
from pass2_fixtures import make_chapter
from test_pass2_run import good_answer
from test_pass2_timing import clip, cue, entry, said, world  # noqa: F401 (fixtures)

CFG = config.defaults()
# the fixture's scene is 100-115 s; row 5 of demo_002 is its unplaced line


def add_line(tmp_path, t, end, score, order=5):
    path = tmp_path / "data" / "ch1" / "lines.json"
    got = json.loads(path.read_text(encoding="utf-8"))
    got["lines"].append(
        {"scene": "ch1-s002", "event": "demo_002", "order": order, "t": t, "end": end, "score": score}
    )  # fmt: skip
    path.write_text(json.dumps(got), encoding="utf-8")


def build(tmp_path):
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    return bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)


def placed(inp):
    return [d["key"] for d in inp.bundle["dialogue"] if d["placed"]]


@pytest.mark.parametrize(
    ("t", "end", "score", "kept"),
    [
        (97.0, 98.0, 0.5, False),  # wholly before the scene
        (99.0, 101.0, 0.79, False),  # cut off by the start
        (114.5, 115.5, 0.5, False),  # cut off by the end
        (114.0, 115.0, 0.5, True),  # exactly on the end border
        (100.0, 100.4, 0.5, True),  # exactly on the start border
        (99.9996, 100.4, 0.5, True),  # within EPS of it
        (97.0, 98.0, 0.8, True),  # strong: the Pass 2 step is shut instead
    ],
)
def test_a_weak_line_outside_the_borders_is_not_placed(tmp_path, t, end, score, kept):
    make_chapter(tmp_path / "data", tmp_path / "table")
    add_line(tmp_path, t, end, score)
    assert ("demo_002:5" in placed(build(tmp_path))) is kept


def test_a_line_without_a_time_is_not_placed(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    add_line(tmp_path, None, None, 0.9)
    assert "demo_002:5" not in placed(build(tmp_path))


def write_scene(tmp_path, inp, out):
    got = run.run_scene(inp, lambda b, n: good_answer(inp), "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "written"
    return out.read_bytes()


def refuse(bundle_doc, note):
    raise AssertionError("an already written scene was asked again")


def test_a_scene_written_before_this_rule_stays_cached_byte_for_byte(tmp_path, monkeypatch):
    make_chapter(tmp_path / "data", tmp_path / "table")
    add_line(tmp_path, 97.0, 98.0, 0.5)
    out = tmp_path / "pass2.json"
    with monkeypatch.context() as m:
        m.setattr(bundle, "STRONG", 0.0)  # every line placed, as before
        before = write_scene(tmp_path, build(tmp_path), out)
    got = run.run_scene(build(tmp_path), refuse, "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "cached" and out.read_bytes() == before


def test_the_sonnet_writer_keeps_an_already_written_scene_too(tmp_path, monkeypatch):
    make_chapter(tmp_path / "data", tmp_path / "table")
    add_line(tmp_path, 97.0, 98.0, 0.5)
    out = tmp_path / "pass2.json"

    def sonnet():
        return claude_writer.without_game_lines(build(tmp_path), 6)

    with monkeypatch.context() as m:
        m.setattr(bundle, "STRONG", 0.0)
        write_scene(tmp_path, sonnet(), out)
    got = run.run_scene(sonnet(), refuse, "m:1", "d" * 64, CFG, 15.0, out, offsite=True)
    assert got.status == "cached"


def test_a_scene_whose_inputs_changed_is_written_without_the_weak_line(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    add_line(tmp_path, 97.0, 98.0, 0.5)
    out = tmp_path / "pass2.json"
    write_scene(tmp_path, build(tmp_path), out)
    assert json.loads(out.read_text("utf-8"))["key"] == bundle.cache_key(build(tmp_path), "d" * 64, run.PROMPT)  # fmt: skip
    assert "demo_002:5" not in placed(build(tmp_path))


def straddle(world, score):  # noqa: F811
    """A line from before the scene to 7 s into it, over the one the world already has."""
    start = world.scenes[0]["start"]
    path = world.data / "ch1" / "lines.json"
    got = json.loads(path.read_text(encoding="utf-8"))
    got["lines"] = [{"scene": "ch1-s001", "event": "demo_1", "order": 1, "t": start - 1.0,
                     "end": start + 7.0, "score": score}]  # fmt: skip
    path.write_text(json.dumps(got), encoding="utf-8")


def test_timing_does_not_wait_out_a_weak_line_outside_the_borders(world):  # noqa: F811
    path = world.scene("ch1-s001", [cue(1, 4.0, [2])])
    straddle(world, 0.5)
    world.seen = said(1, 5.5)
    assert world.timing() == 0
    assert 5.5 <= entry(path, 1)["at"] < 7.0


def test_a_timing_made_before_this_rule_stays_cached(world, monkeypatch, capsys):  # noqa: F811
    path = world.scene("ch1-s001", [cue(1, 4.0, [2])])
    straddle(world, 0.5)
    world.seen = said(1, 5.5)
    with monkeypatch.context() as m:
        m.setattr(bundle, "STRONG", 0.0)
        assert world.timing() == 0
    before, looks = path.read_bytes(), len(world.looks)
    capsys.readouterr()
    assert world.timing() == 0
    assert "ch1-s001 timing: cached" in capsys.readouterr().out
    assert path.read_bytes() == before and len(world.looks) == looks
