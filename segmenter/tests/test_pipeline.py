import json
from dataclasses import replace

import pytest
from fleet_segment import pipeline
from fleet_segment.edges import Edges
from fleet_segment.pipeline import Job, Tools, calibrate, run
from fleet_segment.table import SegmentError
from fleet_segment.transcribe import Segment

# Chapter: movie e01_001_001 (2 lines) heard at 100-110 s; evt e01_004_001 (2 voiced lines) at 700-720 s.
HEARD = {
    0.0: [
        Segment(100.0, 103.0, "the lantern is lit"),
        Segment(106.0, 110.0, "nobody answers the bell"),
    ],
    600.0: [
        Segment(700.0, 703.0, "hold the gate until dawn"),
        Segment(711.0, 714.0, "the river is rising fast"),
    ],
}


def make_tools(calls, length=3600.0, heard=HEARD):
    def transcriber(source, start, chunk):
        calls.append(start)
        return heard.get(start, [])

    def edges(video, lo, hi):
        blacks = [(95.0, 98.0), (111.0, 113.0), (720.0, 722.0)]
        cuts = [697.95]
        return Edges(
            tuple(b for b in blacks if lo <= b[0] <= hi or lo <= b[1] <= hi),
            tuple(c for c in cuts if lo <= c <= hi),
        )

    return Tools(transcriber, edges, lambda v: length, lambda p: "ab" * 32, "segmenter@test")


@pytest.fixture
def job(tmp_path, make_table):
    (tmp_path / "data" / "ch1").mkdir(parents=True)
    (tmp_path / "data" / "v.mkv").write_bytes(b"x")
    return Job(tmp_path / "data", "ch1", tmp_path / "data" / "v.mkv", make_table())


def write_calibration(job, fps=30.0, delay=0.0, fallback=False):
    (job.data / "ch1" / "calibration.json").write_text(
        json.dumps({"fps": fps, "delay": delay, "fallback": fallback})
    )


def test_run_writes_the_contract_and_no_text(job):
    write_calibration(job)
    report = run(job, make_tools([]), plot=True)
    doc = json.loads((job.data / "ch1" / "borders.json").read_text(encoding="utf-8"))
    assert (
        doc["chapter"] == "ch1" and doc["producer"] == "segmenter@test" and doc["source"] == "v.mkv"
    )
    assert doc["source_sha256"] == "ab" * 32
    assert [s["event"] for s in doc["scenes"]] == ["e01_001_001", "e01_004_001"]
    assert [s["scene"] for s in doc["scenes"]] == ["ch1-s001", "ch1-s002"]
    for s in doc["scenes"]:
        assert 0 <= s["start"] < s["end"]
        assert set(s) >= {
            "scene",
            "event",
            "kind",
            "start",
            "end",
            "confidence",
            "reasons",
            "cuts",
            "events",
        }
    evt = doc["scenes"][1]
    assert evt["start"] == 697.95  # 700 - 60/30 = 698.0, snapped to the cut
    lines = (job.data / "ch1" / "lines.json").read_text(encoding="utf-8")
    svg = (job.data / "ch1" / "alignment.svg").read_text(encoding="utf-8")
    for text in ("lantern", "gate", "river"):
        assert text not in lines and text not in svg
    assert report["scenes"] == 2 and report["not_found"] == []


def test_rerun_is_byte_identical(job):
    write_calibration(job)
    run(job, make_tools([]))
    first = (job.data / "ch1" / "borders.json").read_bytes()
    run(job, make_tools([]))
    assert (job.data / "ch1" / "borders.json").read_bytes() == first


def test_transcribes_until_the_last_scene_plus_one_chunk(job):
    write_calibration(job)
    calls = []
    run(job, make_tools(calls))
    assert calls == [0.0, 600.0, 1200.0]


def test_stop_check_only_aligns_the_target_scene(job, monkeypatch):
    write_calibration(job)
    sizes = []
    real = pipeline.align

    def counting(lines, segments):
        sizes.append(len(lines))
        return real(lines, segments)

    monkeypatch.setattr(pipeline, "align", counting)
    run(job, make_tools([]))
    assert len(sizes) >= 2
    assert all(n == 2 for n in sizes[:-1])  # e01_004_001 has 2 voiced lines
    assert sizes[-1] == 4  # the final alignment sees every line


def test_stops_at_video_end(job):
    write_calibration(job)
    calls = []
    report = run(job, make_tools(calls, length=650.0, heard={0.0: HEARD[0.0]}))
    assert calls == [0.0, 600.0]
    assert report["not_found"] == ["e01_004_001"]


def test_negative_start_is_clamped_to_zero(job):
    write_calibration(job)
    heard = {
        0.0: [
            Segment(1.0, 4.0, "hold the gate until dawn"),
            Segment(12.0, 15.0, "the river is rising fast"),
        ]
    }
    tools = make_tools([], heard=heard)
    tools = Tools(
        tools.transcriber, lambda v, lo, hi: Edges((), ()), tools.duration, tools.sha256, "p"
    )
    run(job, tools)
    doc = json.loads((job.data / "ch1" / "borders.json").read_text(encoding="utf-8"))
    evt = next(s for s in doc["scenes"] if s["event"] == "e01_004_001")
    assert evt["start"] == 0.0 and "start clamped to 0" in evt["reasons"]


def test_existing_ids_are_kept(job):
    write_calibration(job)
    (job.data / "ch1" / "borders.confirmed.json").write_text(
        json.dumps(
            {
                "chapter": "ch1",
                "scenes": [
                    {"scene": "ch1-s007", "event": "e01_004_001", "start": 697.0, "end": 720.0}
                ],
            }
        )
    )
    run(job, make_tools([]))
    doc = json.loads((job.data / "ch1" / "borders.json").read_text(encoding="utf-8"))
    assert [s["scene"] for s in doc["scenes"]] == ["ch1-s008", "ch1-s007"]


def test_run_writes_heard_text_beside_a_text_free_lines_file(job):
    # A line is keyed by its game event and order ("<event>:<order>"): the shared fixture reuses order 1 in two scenes.
    write_calibration(job)
    report = run(job, make_tools([]))
    heard = json.loads((job.data / "ch1" / "heard.json").read_text(encoding="utf-8"))
    lines = json.loads((job.data / "ch1" / "lines.json").read_text(encoding="utf-8"))["lines"]
    keys = {f"{l['event']}:{l['order']}" for l in lines}
    assert (heard["chapter"], heard["source_sha256"]) == ("ch1", "ab" * 32)
    assert set(heard["heard"]) == keys and len(keys) == 4
    assert sorted(heard["heard"].values()) == [
        "hold the gate until dawn",
        "nobody answers the bell",
        "the lantern is lit",
        "the river is rising fast",
    ]
    text = (job.data / "ch1" / "lines.json").read_text(encoding="utf-8")
    assert "lantern" not in text and "heard" not in text
    assert (report["chapter"], report["source_sha256"]) == ("ch1", "ab" * 32)


def test_run_without_calibration_refuses(job):
    with pytest.raises(SegmentError, match="calibrate"):
        run(job, make_tools([]))


def _calibrated(job, chapter, delay, fallback=False):
    (job.data / chapter).mkdir(exist_ok=True)
    (job.data / chapter / "calibration.json").write_text(
        json.dumps({"fps": 30, "delay": delay, "fallback": fallback})
    )


def _evt_start(job):
    doc = json.loads((job.data / "ch1" / "borders.json").read_text(encoding="utf-8"))
    return next(s for s in doc["scenes"] if s["kind"] == "evt")["explain"]["start"]


def test_a_new_chapter_borrows_the_nearest_chapters_calibration(job):
    _calibrated(job, "ch5", 0.4)
    _calibrated(job, "ch3", 0.25)
    _calibrated(job, "ch1-s001", 0.9)  # a scene folder is not a chapter
    report = run(job, make_tools([]))
    assert _evt_start(job)["delay"] == 0.25
    assert report["calibration_from"] == "ch3"
    assert (
        "timing borrowed from ch3: this chapter has no calibration of its own yet"
        in report["notes"]
    )
    # not copied: a file here would read as measured on this chapter
    assert not (job.data / "ch1" / "calibration.json").exists()


def test_a_chapters_own_calibration_wins_and_adds_no_note(job):
    write_calibration(job, delay=0.1)
    _calibrated(job, "ch2", 0.4)
    report = run(job, make_tools([]))
    assert _evt_start(job)["delay"] == 0.1
    assert report["calibration_from"] == "ch1"
    assert not any("borrowed" in n for n in report["notes"])


def test_a_tie_borrows_from_the_earlier_chapter(job):
    _calibrated(job, "ch2", 0.4)
    _calibrated(job, "ch0", 0.2)
    assert run(job, make_tools([]))["calibration_from"] == "ch0"


def test_a_chapters_own_failed_calibration_is_used_not_replaced(job):
    write_calibration(job, fallback=True)  # measured here and found not to fit: do not hide that
    _calibrated(job, "ch2", 0.4)
    assert run(job, make_tools([]))["calibration_from"] == "ch1"


def test_a_failed_calibration_is_never_borrowed(job):
    _calibrated(job, "ch2", 0.4, fallback=True)
    with pytest.raises(SegmentError, match="calibrate"):
        run(job, make_tools([]))


def test_a_broken_borrowed_calibration_names_its_chapter(job):
    (job.data / "ch2").mkdir()
    (job.data / "ch2" / "calibration.json").write_text('{"fps": 30}')
    with pytest.raises(SegmentError, match="ch2/calibration.json has no delay"):
        run(job, make_tools([]))


def test_calibrate_writes_calibration(job):
    (job.data / "ch1" / "borders.confirmed.json").write_text(
        json.dumps(
            {
                "chapter": "ch1",
                "scenes": [
                    {"scene": "ch1-s002", "event": "e01_004_001", "start": 697.95, "end": 720.0}
                ],
            }
        )
    )
    report = calibrate(job, make_tools([]))
    cal = json.loads((job.data / "ch1" / "calibration.json").read_text(encoding="utf-8"))
    assert cal["fps"] == 30.0 and abs(cal["delay"] - 0.05) < 0.001 and cal["fallback"] is False
    assert report["samples"] == 1


def test_calibrate_without_confirmed_borders_refuses(job):
    with pytest.raises(SegmentError, match="borders.confirmed.json"):
        calibrate(job, make_tools([]))


def _confirmed(job, text):
    (job.data / "ch1" / "borders.confirmed.json").write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("[1]", "not a JSON object"),
        (
            '{"scenes": [{"scene": "ch1-s001", "end": 5}]}',
            "borders.confirmed.json has a scene with no start",
        ),
        (
            '{"scenes": [{"scene": "ch1-s001", "start": "x", "end": 5}]}',
            "borders.confirmed.json start is not a number",
        ),
        ('{"scenes": [{"scene": "ch1-s001", "start": true, "end": 5}]}', "is not a number"),
    ],
)
def test_malformed_confirmed_borders_are_segment_errors(job, text, match):
    _confirmed(job, text)
    with pytest.raises(SegmentError, match=match):
        calibrate(job, make_tools([]))


def test_undecodable_json_is_a_segment_error(job):
    (job.data / "ch1" / "borders.confirmed.json").write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(SegmentError, match="borders.confirmed.json"):
        calibrate(job, make_tools([]))


@pytest.mark.parametrize(
    ("body", "match"),
    [
        ({"delay": 0, "fallback": False}, "calibration.json has no fps"),
        ({"fps": 0, "delay": 0, "fallback": False}, "calibration.json fps must be above 0"),
        ({"fps": 30, "delay": "x", "fallback": False}, "delay is not a number"),
        ({"fps": 30, "delay": 0, "fallback": "no"}, "fallback is not true or false"),
    ],
)
def test_malformed_calibration_is_a_segment_error(job, body, match):
    (job.data / "ch1" / "calibration.json").write_text(json.dumps(body))
    with pytest.raises(SegmentError, match=match):
        run(job, make_tools([]))


def test_old_borders_cannot_reuse_a_confirmed_id(job):
    write_calibration(job)
    _confirmed(
        job,
        json.dumps(
            {"scenes": [{"scene": "ch1-s007", "event": "e01_004_001", "start": 1, "end": 2}]}
        ),
    )
    (job.data / "ch1" / "borders.json").write_text(
        json.dumps(
            {"scenes": [{"scene": "ch1-s007", "event": "e01_001_001", "start": 1, "end": 2}]}
        )
    )
    run(job, make_tools([]))
    doc = json.loads((job.data / "ch1" / "borders.json").read_text(encoding="utf-8"))
    ids = {s["event"]: s["scene"] for s in doc["scenes"]}
    assert ids["e01_004_001"] == "ch1-s007" and ids["e01_001_001"] == "ch1-s008"


def test_one_stray_match_does_not_stop_the_run(job):
    write_calibration(job)
    heard = {
        0.0: [*HEARD[0.0], Segment(50.0, 53.0, "hold the gate until dawn")],
        600.0: HEARD[600.0],
    }
    calls = []
    run(job, make_tools(calls, heard=heard))
    # a stray hit of one of the two target lines in chunk 0 is not enough; both lines are heard in chunk 600
    assert calls == [0.0, 600.0, 1200.0]


def test_stop_needs_the_share_of_distinct_lines_across_chunks(job):
    write_calibration(job)
    heard = {
        0.0: [*HEARD[0.0], Segment(50.0, 53.0, "hold the gate until dawn")],
        600.0: [Segment(711.0, 714.0, "the river is rising fast")],
    }
    calls = []
    run(job, make_tools(calls, heard=heard))
    assert calls == [0.0, 600.0, 1200.0]  # line 1 in chunk 0 + line 3 in chunk 600 reach 2 of 2


def test_report_splits_fresh_and_cached_minutes(job):
    write_calibration(job)
    first = run(job, make_tools([]))
    assert (first["minutes_transcribed"], first["minutes_cached"]) == (30.0, 0.0)
    calls = []
    second = run(job, make_tools(calls))
    assert calls == []
    assert (second["minutes_transcribed"], second["minutes_cached"]) == (0.0, 30.0)


def test_source_is_recorded_relative_to_data(job):
    write_calibration(job)
    sub = job.data / "sub"
    sub.mkdir()
    (sub / "v.mkv").write_bytes(b"x")
    run(Job(job.data, "ch1", sub / "v.mkv", job.table), make_tools([]))
    doc = json.loads((job.data / "ch1" / "borders.json").read_text(encoding="utf-8"))
    assert doc["source"] == "sub/v.mkv"


def test_source_outside_data_is_refused(job, tmp_path):
    write_calibration(job)
    (tmp_path / "other.mkv").write_bytes(b"x")
    with pytest.raises(SegmentError, match="the video must be inside the --data folder"):
        run(Job(job.data, "ch1", tmp_path / "other.mkv", job.table), make_tools([]))


def test_report_compares_with_confirmed_evt_scenes_in_frames(job):
    write_calibration(job)
    _confirmed(
        job,
        json.dumps(
            {
                "scenes": [
                    {"scene": "ch1-s002", "event": "e01_004_001", "start": 696.95, "end": 719.0},
                    {"scene": "ch1-s001", "event": "e01_001_001", "start": 90.0, "end": 111.0},
                ]
            }
        ),
    )
    report = run(job, make_tools([]))
    # only the EVT scene is compared; start 697.95 vs 696.95 is 30 frames at 30 fps
    assert report["vs_confirmed"] == [{"scene": "ch1-s002", "start_frames": 30, "end_frames": 30}]


def test_calibrate_does_not_map_a_blank_scene_onto_a_confirmed_event(job):
    _confirmed(
        job,
        json.dumps(
            {
                "scenes": [
                    {"scene": "ch1-s002", "event": "e01_004_001", "start": 697.95, "end": 720.0},
                    {"scene": "ch1-s003", "event": "", "start": 690.0, "end": 730.0},
                ]
            }
        ),
    )
    report = calibrate(job, make_tools([]))
    assert report["notes"][0] == "ch1-s003: no aligned scene inside its borders; not carried over"


def test_calibrate_maps_a_blank_scene_to_an_evt_event_before_a_movie(job):
    _confirmed(
        job,
        json.dumps({"scenes": [{"scene": "ch1-s001", "event": "", "start": 90.0, "end": 730.0}]}),
    )
    report = calibrate(job, make_tools([]))
    assert report["notes"][0] == "ch1-s001: also contains e01_001_001; mapped to e01_004_001"
    assert report["samples"] == 1


def test_calibrate_reports_cached_minutes(job):
    _confirmed(
        job,
        json.dumps({"scenes": [{"scene": "ch1-s001", "event": "", "start": 90.0, "end": 730.0}]}),
    )
    calibrate(job, make_tools([]))
    again = calibrate(job, make_tools([]))
    assert (again["minutes_transcribed"], again["minutes_cached"]) == (0.0, 30.0)


def test_known_lists_a_leftover_scene_as_a_blank_one_marked_leftover(job):
    _confirmed(
        job,
        json.dumps(
            {"scenes": [{"scene": "ch1-x001", "kind": "leftover", "start": 1.0, "end": 9.0}]}
        ),
    )
    known, blank = pipeline._known(job.data / "ch1")
    assert known == {}
    assert blank == [{"scene": "ch1-x001", "start": 1.0, "end": 9.0, "leftover": True}]


def test_calibrate_never_maps_or_samples_a_leftover_scene(job):
    _confirmed(
        job,
        json.dumps(
            {
                "scenes": [
                    {"scene": "ch1-s002", "event": "e01_004_001", "start": 697.95, "end": 720.0},
                    {"scene": "ch1-x001", "kind": "leftover", "start": 90.0, "end": 730.0},
                ]
            }
        ),
    )
    report = calibrate(job, make_tools([]))
    assert report["samples"] == 1  # the leftover would have claimed e01_001_001 and added a sample
    assert all("ch1-x001" not in n for n in report["notes"])


def _progress(out):
    return [json.loads(x.split(" ", 1)[1]) for x in out.splitlines() if x.startswith("::progress ")]


def test_run_reports_each_chunk_and_scene_when_asked(job, monkeypatch, capsys):
    write_calibration(job)
    monkeypatch.setenv("FLEET_PROGRESS", "1")
    run(job, make_tools([]))
    got = _progress(capsys.readouterr().out)
    heard = [p for p in got if p["step"] == "transcribe"]
    assert [(p["done"], p["total"], p["item"]) for p in heard] == [
        (1, 6, "600"),
        (2, 6, "1200"),
        (3, 6, "1800"),
    ]
    placed = [p for p in got if p["step"] == "place"]
    assert [p["done"] for p in placed] == list(range(1, placed[0]["total"] + 1))
    assert all(p["item"].startswith("ch1-s") for p in placed)


def test_run_prints_no_progress_unless_asked(job, monkeypatch, capsys):
    write_calibration(job)
    monkeypatch.delenv("FLEET_PROGRESS", raising=False)
    run(job, make_tools([]))
    assert capsys.readouterr().out == ""


def _collapsing_tools(calls):
    """Chunk 0 comes back as one long stretch with three words; the second try hears line 1."""
    again = [Segment(s.start - 85.0, s.end - 85.0, s.text) for s in HEARD[0.0]]  # inside its piece
    heard = {0.0: [Segment(10.0, 66.0, "uh uh uh")], 10.0: again, 600.0: HEARD[600.0]}
    return make_tools(calls, heard=heard)


def test_a_redone_stretch_counts_only_its_own_minutes_as_fresh(job):
    write_calibration(job)
    first = run(job, _collapsing_tools([]))
    assert (first["minutes_transcribed"], first["minutes_cached"]) == (30.0, 0.0)
    (chunk,) = (job.data / "transcript").glob("*-0000000.json")
    chunk.write_text('[{"start": 10.0, "end": 66.0, "text": "uh uh uh"}]', encoding="utf-8")
    calls = []
    second = run(job, _collapsing_tools(calls))
    assert calls == [10.0, 38.0]
    assert (second["minutes_transcribed"], second["minutes_cached"]) == (0.9, 29.1)


def test_a_failed_second_try_is_a_note_and_the_run_goes_on(job):
    write_calibration(job)
    good = _collapsing_tools([])

    def transcriber(source, start, length):
        if length < 600.0:
            raise SegmentError("no transcribe extra")
        return good.transcriber(source, start, length)

    report = run(job, replace(good, transcriber=transcriber))
    (note,) = [n for n in report["notes"] if "second try" in n]
    assert "0:00:10" in note and "SegmentError" in note
    assert "uh uh" not in note  # what was heard stays out of the report


def test_run_writes_the_places_it_hears_from_the_cache(job):
    write_calibration(job)
    run(job, make_tools([]))
    doc = json.loads((job.data / "ch1" / "missed.json").read_text(encoding="utf-8"))
    assert doc["chapter"] == "ch1" and doc["source_sha256"] == "ab" * 32
    assert doc["sightings"] == []  # each event here has 2 lines: never enough
