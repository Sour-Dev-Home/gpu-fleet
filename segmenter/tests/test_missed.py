"""Scenes heard by their speech wherever it falls (ADR 0153). Invented lines only."""

import json

import pytest
from conftest import write_jsonl
from fleet_segment import cli, missed
from fleet_segment.edges import Edges
from fleet_segment.table import Line, Scene
from fleet_segment.transcribe import Segment

COPPER = (
    "The copper kettle started to whistle.",
    "Seven pigeons crossed the market square.",
    "Grandfather mended his yellow umbrella.",
    "Nobody remembered the orchard password.",
)
HARBOUR = (
    "The harbour master counted empty barrels.",
    "A violet ribbon floated under the bridge.",
    "Winter arrived before the bakery opened.",
)


def scene(event, texts, kind="evt"):
    lines = tuple(Line(event, i, t, None) for i, t in enumerate(texts, 1))
    return Scene(event, kind, lines, None)


def said(at, text, seconds=3.0):
    return Segment(at, at + seconds, text)


def orders(sighting):
    return [m.line.order for m in sighting.matches]


def test_an_event_out_of_story_order_is_found():
    segments = [said(100 + 10 * i, t) for i, t in enumerate(HARBOUR)]
    segments += [said(5000 + 10 * i, t) for i, t in enumerate(COPPER)]
    got = missed.find([scene("e01_a", COPPER), scene("e01_b", HARBOUR)], segments)
    assert [(s.event, orders(s), s.of) for s in got] == [
        ("e01_b", [1, 2, 3], 3),
        ("e01_a", [1, 2, 3, 4], 4),
    ]


def test_two_lines_are_not_enough_however_many_pieces_they_are_heard_as():
    first = COPPER[0].split()
    segments = [
        said(100, " ".join(first[:3]), 1),
        said(101, " ".join(first[3:]), 1),
        said(105, COPPER[1]),
        said(110, COPPER[1]),  # the same line again
    ]
    assert missed.find([scene("e01_a", COPPER)], segments) == []


def test_lines_more_than_a_minute_apart_are_not_one_place():
    segments = [said(100 + 70 * i, t) for i, t in enumerate(COPPER[:3])]
    assert missed.find([scene("e01_a", COPPER)], segments) == []


def test_lines_in_reverse_order_are_not_the_event():
    segments = [said(100 + 10 * i, t) for i, t in enumerate(reversed(COPPER[:3]))]
    assert missed.find([scene("e01_a", COPPER)], segments) == []


def test_one_stray_line_out_of_order_is_left_out():
    texts = [COPPER[3], COPPER[0], COPPER[1], COPPER[2]]
    segments = [said(100 + 10 * i, t) for i, t in enumerate(texts)]
    got = missed.find([scene("e01_a", COPPER)], segments)
    assert [orders(s) for s in got] == [[1, 2, 3]]


def test_a_poor_match_does_not_count():
    segments = [
        said(100, COPPER[0]),
        said(110, COPPER[1]),
        said(120, "grandfather sold his yellow car today"),
    ]
    assert missed.find([scene("e01_a", COPPER)], segments) == []


def test_events_sharing_lines_are_suggested_once_the_stronger_one():
    segments = [said(100 + 10 * i, t) for i, t in enumerate(COPPER)]
    twin = scene("e01_twin", COPPER[:3])
    got = missed.find([twin, scene("e01_a", COPPER)], segments)
    assert [s.event for s in got] == ["e01_a"]


def edges(lo, hi):
    blacks = [(96.0, 98.0), (135.0, 137.0)]
    return Edges(tuple(b for b in blacks if b[1] >= lo and b[0] <= hi), ())


def test_the_file_holds_borders_at_the_fades_and_no_words():
    segments = [said(100 + 10 * i, t) for i, t in enumerate(COPPER)]
    placed = [{"start": 50, "end": 60}, {"start": 200, "end": 230}]
    doc = missed.document("ch1", "ab" * 32, [scene("e01_a", COPPER)], segments, edges, placed)
    (found,) = doc["sightings"]
    assert (found["event"], found["kind"], found["of"]) == ("e01_a", "evt", 4)
    assert (found["start"], found["end"]) == (98.0, 135.0)
    assert next((x["order"], x["t"], x["end"]) for x in found["lines"]) == (1, 100.0, 103.0)
    assert set(found["lines"][0]) == {"order", "t", "end", "score"}
    assert "kettle" not in json.dumps(doc)
    assert doc["source_sha256"] == "ab" * 32


def test_only_speech_near_the_chapters_scenes_is_searched():
    """The app offers gaps between the first and last scene only, so the rest of the video is time spent for nothing."""
    placed = [{"start": 1000, "end": 1100}, {"start": 3000, "end": 3100}]

    def found(at):
        segments = [said(at + 10 * i, t) for i, t in enumerate(COPPER)]
        sha = "ab" * 32
        doc = missed.document("ch1", sha, [scene("e01_a", COPPER)], segments, edges, placed)
        return len(doc["sightings"])

    assert [found(at) for at in (300, 500, 2000, 3600, 3800)] == [0, 1, 1, 1, 0]


def test_a_failed_stretch_does_not_stretch_a_scene():
    """A collapsed segment (ADR 0152) starts minutes before its few words: its times place nothing."""
    words = COPPER[0].split()
    segments = [Segment(100.0, 262.0, " ".join(words[:2])), said(262, " ".join(words[2:]))]
    segments += [said(270 + 10 * i, t) for i, t in enumerate(COPPER[1:])]
    placed = [{"start": 50, "end": 60}, {"start": 400, "end": 430}]
    doc = missed.document("ch1", "ab" * 32, [scene("e01_a", COPPER)], segments, edges, placed)
    (found,) = doc["sightings"]
    assert found["start"] >= 252 and min(x["t"] for x in found["lines"]) >= 262


@pytest.fixture
def chapter(tmp_path, make_table):
    """A data folder with a cached transcript and a borders.json listing the event elsewhere."""
    rows = [
        {
            "scene": "e01_004_001",
            "order": i,
            "source": "evt",
            "startFrame": i,
            "text": t,
            "voice": "v",
        }
        for i, t in enumerate(COPPER, 1)
    ]
    data = tmp_path / "data"
    (data / "ch1").mkdir(parents=True)
    (data / "transcript").mkdir()
    sha = "ab" * 32
    cached = [
        {"start": 100.0 + 10 * i, "end": 103.0 + 10 * i, "text": t} for i, t in enumerate(COPPER)
    ]
    write_jsonl(data / "transcript" / "unused.jsonl", [])
    (data / "transcript" / f"{sha[:16]}-small-0000000.json").write_text(json.dumps(cached))
    borders = {
        "chapter": "ch1",
        "source": "v.mkv",
        "source_sha256": sha,
        "producer": "t",
        "scenes": [
            {"scene": "ch1-s001", "event": "e01_004_001", "kind": "evt", "start": 700, "end": 730}
        ],
    }
    (data / "ch1" / "borders.json").write_text(json.dumps(borders))
    return data, make_table(rows=rows, timeline=[])


def run_cli(monkeypatch, capsys, chapter, *more):
    data, table = chapter
    monkeypatch.setattr(cli, "detect", lambda video, lo, hi: edges(lo, hi))
    argv = ["missed", "--data", str(data), "--chapter", "ch1", "--table", str(table), *more]
    code = cli.main(argv)
    return code, capsys.readouterr()


def test_the_command_prints_ids_and_times_and_writes_the_file(monkeypatch, capsys, chapter):
    code, out = run_cli(monkeypatch, capsys, chapter)
    assert code == 0
    assert "kettle" not in out.out + out.err
    (row,) = json.loads(out.out)["sightings"]
    assert row["event"] == "e01_004_001" and (row["start"], row["end"]) == (98.0, 135.0)
    assert row["listed"] == {"scene": "ch1-s001", "start": 700, "end": 730}
    assert row["covered_by"] == []
    assert [x[0] for x in row["lines"]] == [1, 2, 3, 4]
    assert (chapter[0] / "ch1" / "missed.json").is_file()


def test_a_dry_run_writes_nothing(monkeypatch, capsys, chapter):
    before = sorted(p for p in chapter[0].rglob("*"))
    code, out = run_cli(monkeypatch, capsys, chapter, "--dry-run")
    assert code == 0 and json.loads(out.out)["sightings"]
    assert sorted(p for p in chapter[0].rglob("*")) == before


def test_a_chapter_with_no_transcript_finds_nothing(monkeypatch, capsys, chapter):
    for p in (chapter[0] / "transcript").iterdir():
        p.unlink()
    code, out = run_cli(monkeypatch, capsys, chapter)
    assert code == 0 and json.loads(out.out)["sightings"] == []


def test_a_missing_table_is_a_plain_error(monkeypatch, capsys, chapter):
    code, out = run_cli(monkeypatch, capsys, (chapter[0], chapter[0] / "nowhere"))
    assert code == 2 and "script-table.jsonl" in out.err
