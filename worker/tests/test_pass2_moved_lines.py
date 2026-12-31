"""A moved scene's line times, from fleet-review's lines.moved.json (ADR 0153). Invented lines only."""

import hashlib
import json
import shutil

import pytest
from fleet_worker.pass2 import bundle, config
from pass2_fixtures import make_chapter, write

CFG = config.defaults()


def doc(path):
    return json.loads(path.read_text(encoding="utf-8"))


def two_scenes(tmp_path):
    """make_chapter's ch1-s002 (100-115 s, demo_002) and a second one like it, ch1-s003 (200-215 s, demo_003)."""
    data, table = tmp_path / "data", tmp_path / "table"
    make_chapter(data, table)
    ch = data / "ch1"
    confirmed = doc(ch / "borders.confirmed.json")
    confirmed["scenes"].append(
        {"scene": "ch1-s003", "event": "demo_003", "kind": "evt", "start": 200.0, "end": 215.0}
    )
    write(ch / "borders.confirmed.json", confirmed)
    lines = doc(ch / "lines.json")["lines"]
    lines += [
        dict(x, scene="ch1-s003", event="demo_003", t=x["t"] + 100, end=x["end"] + 100)
        for x in lines
    ]
    write(ch / "lines.json", {"lines": lines})
    shutil.copytree(data / "ch1-s002", data / "ch1-s003")
    manifest = (
        (data / "ch1-s003" / "manifest.tsv").read_text(encoding="utf-8").replace("\t1\t1", "\t1\t2")
    )
    (data / "ch1-s003" / "manifest.tsv").write_text(manifest, encoding="utf-8")
    rows = (table / "script-table.jsonl").read_text(encoding="utf-8")
    (table / "script-table.jsonl").write_text(
        rows + rows.replace("demo_002", "demo_003"), encoding="utf-8"
    )
    return data, table


def move(data, times=(105.0, 108.0), scene="ch1-s002"):
    lines = [{"order": o, "t": t, "end": t + 2.0, "score": 0.9} for o, t in zip((3, 4), times)]
    write(
        data / "ch1" / "lines.moved.json",
        {"events": {"demo_002": {"scene": scene, "lines": lines}}},
    )


def build(data, table, scene):
    ch = bundle.load_chapter(data, "ch1", table)
    return ch, bundle.build_scene(ch, data, scene, CFG, 15.0)


def times(ch, event):
    return [(x["scene"], x["order"], x["t"]) for x in ch.lines if x["event"] == event]


def test_a_moved_event_is_timed_from_its_new_place(tmp_path):
    data, table = two_scenes(tmp_path)
    before = (data / "ch1" / "lines.json").read_bytes()
    old, _ = build(data, table, "ch1-s002")
    move(data)
    ch, inp = build(data, table, "ch1-s002")
    assert times(ch, "demo_002") == [("ch1-s002", 3, 105.0), ("ch1-s002", 4, 108.0)]
    assert times(ch, "demo_003") == times(old, "demo_003")
    assert ch.lines_sha256 == hashlib.sha256(before).hexdigest()
    # the input is the one a segmenter run that heard them there would give
    heard = doc(data / "ch1" / "lines.json")["lines"]
    for x in heard:
        if x["event"] == "demo_002":
            x["t"] = {3: 105.0, 4: 108.0}[x["order"]]
            x["end"] = x["t"] + 2.0
    (data / "ch1" / "lines.moved.json").unlink()
    write(data / "ch1" / "lines.json", {"lines": heard})
    _, again = build(data, table, "ch1-s002")
    assert (again.bundle, again.skeleton) == (inp.bundle, inp.skeleton)


def test_another_scene_keeps_its_cache_key_and_its_box_times(tmp_path):
    data, table = two_scenes(tmp_path)
    ch_dir = data / "ch1"
    sha = hashlib.sha256((ch_dir / "lines.json").read_bytes()).hexdigest()
    boxes = [
        {
            "event": e,
            "order": o,
            "box_open": t,
            "box_close": t + 2.0,
            "box": "detected",
            "reasons": [],
        }
        for e, o, t in (("demo_002", 3, 102.0), ("demo_003", 3, 202.0))
    ]
    write(
        ch_dir / "boxes.json",
        {"chapter": "ch1", "lines_sha256": sha, "lines": boxes, "unmatched": []},
    )
    key = lambda inp: bundle.cache_key(inp, "d" * 64, "pass2-v2")
    _, other = build(data, table, "ch1-s003")
    _, mine = build(data, table, "ch1-s002")
    move(data)
    ch, moved = build(data, table, "ch1-s002")
    assert key(build(data, table, "ch1-s003")[1]) == key(other)
    assert key(moved) != key(mine)
    assert sorted(ch.boxes) == ["demo_003:3"]  # the moved event's box was found at its old place


def test_a_renumbered_scene_keeps_its_moved_lines(tmp_path):
    data, table = two_scenes(tmp_path)
    move(data, scene="ch1-s009")
    ch, _ = build(data, table, "ch1-s002")
    assert times(ch, "demo_002") == [("ch1-s002", 3, 105.0), ("ch1-s002", 4, 108.0)]


def test_a_scene_id_that_names_another_event_is_not_used(tmp_path):
    data, table = two_scenes(tmp_path)
    move(data, scene="ch1-s003")  # demo_003's now
    ch = bundle.load_chapter(data, "ch1", table)
    assert times(ch, "demo_002") == [("ch1-s002", 3, 105.0), ("ch1-s002", 4, 108.0)]
    confirmed = doc(data / "ch1" / "borders.confirmed.json")
    confirmed["scenes"] = [s for s in confirmed["scenes"] if s["event"] != "demo_002"]
    write(data / "ch1" / "borders.confirmed.json", confirmed)
    ch = bundle.load_chapter(data, "ch1", table)
    assert [x for x in ch.lines if x["scene"] == "ch1-s003" and x["event"] == "demo_002"] == []
    assert times(ch, "demo_002") == []


@pytest.mark.parametrize("damage", ["{not json", "[]", '{"events": {"demo_002": 1}}'])
def test_a_mirror_that_cannot_be_read_stops_the_run(tmp_path, damage):
    data, table = two_scenes(tmp_path)
    (data / "ch1" / "lines.moved.json").write_text(damage, encoding="utf-8")
    with pytest.raises(bundle.ChapterError, match="lines.moved.json"):
        bundle.load_chapter(data, "ch1", table)
