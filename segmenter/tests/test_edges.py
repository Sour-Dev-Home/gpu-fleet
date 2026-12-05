import shutil
import subprocess
from types import SimpleNamespace

import pytest
from fleet_segment.edges import Edges, detect, duration, fps, parse
from fleet_segment.table import SegmentError

STDERR = """[blackdetect @ 0000] black_start:0 black_end:1.0333 black_duration:1.0333
[Parsed_metadata_2 @ 0000] frame:60 pts:60 pts_time:2
[Parsed_metadata_2 @ 0000] lavfi.scd.time=2
[Parsed_metadata_2 @ 0000] lavfi.scd.time=2
[blackdetect @ 0000] black_start:3.9 black_end:4.5 black_duration:0.6
"""


def test_parse_adds_the_window_offset_and_dedupes_cuts():
    assert parse(STDERR, 100.0) == Edges(((100.0, 101.033), (103.9, 104.5)), (102.0,))


def test_detect_runs_one_window_and_offsets_times():
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return SimpleNamespace(returncode=0, stderr=STDERR)

    e = detect("v.mkv", 100.0, 110.0, run=run)
    assert e.cuts == (102.0,)
    argv = calls[0]
    assert argv[argv.index("-ss") + 1] == "100.000" and argv[argv.index("-t") + 1] == "10.000"


def test_detect_empty_window_runs_nothing():
    assert detect("v.mkv", 5.0, 5.0, run=lambda *a, **k: pytest.fail("ran ffmpeg")) == Edges((), ())


def test_detect_failure_is_a_segment_error():
    with pytest.raises(SegmentError, match="ffmpeg"):
        detect("v.mkv", 0.0, 1.0, run=lambda *a, **k: SimpleNamespace(returncode=1, stderr="boom"))


def _missing(*a, **k):
    raise FileNotFoundError


def test_detect_missing_ffmpeg_is_a_segment_error():
    with pytest.raises(SegmentError, match="ffmpeg is not on PATH"):
        detect("v.mkv", 0.0, 1.0, run=_missing)


def test_duration_missing_ffprobe_is_a_segment_error():
    with pytest.raises(SegmentError, match="ffprobe is not on PATH"):
        duration("v.mkv", run=_missing)


def test_duration_reads_ffprobe():
    run = lambda *a, **k: SimpleNamespace(returncode=0, stdout="183.25\n", stderr="")
    assert duration("v.mkv", run=run) == 183.25


FPS = 30


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not on PATH")
    out = tmp_path_factory.mktemp("clip") / "clip.mp4"
    # 0-1 s black | 1-3 s test pattern (hard cut in) | 3-5 s bars, fading out 4.5-5 s | 5-6 s black
    graph = "[1]null[a];[2]fade=t=out:st=1.5:d=0.5[b];[0][a][b][3]concat=n=4:v=1:a=0,format=yuv420p"
    src = [
        f"color=c=black:s=320x180:r={FPS}:d=1",
        f"testsrc2=s=320x180:r={FPS}:d=2",
        f"smptebars=s=320x180:r={FPS}:d=2",
        f"color=c=black:s=320x180:r={FPS}:d=1",
    ]
    argv = ["ffmpeg", "-v", "error", "-y"]
    for s in src:
        argv += ["-f", "lavfi", "-i", s]
    argv += ["-filter_complex", graph, "-c:v", "libx264", "-g", "1", str(out)]
    subprocess.run(argv, check=True)
    return out


def test_real_clip_edges_within_one_frame(clip):
    e = detect(clip, 0.0, 6.0)
    assert any(abs(end - 1.0) <= 1 / FPS for _, end in e.blacks)
    assert any(abs(c - 3.0) <= 1 / FPS for c in e.cuts)
    assert any(4.5 <= start <= 5.0 + 1 / FPS for start, _ in e.blacks)


def test_real_clip_window_excludes_outside_edges(clip):
    e = detect(clip, 2.0, 4.0)
    assert e.blacks == ()
    assert any(abs(c - 3.0) <= 1 / FPS for c in e.cuts)


def test_fps_reads_ffprobe_fraction():
    run = lambda *a, **k: SimpleNamespace(returncode=0, stdout="30000/1001\n", stderr="")
    assert fps("v.mkv", run=run) == pytest.approx(29.97, abs=0.01)


@pytest.mark.parametrize("out", ["0/0\n", "\n", "N/A\n"])
def test_fps_unreadable_is_a_segment_error(out):
    run = lambda *a, **k: SimpleNamespace(returncode=0, stdout=out, stderr="")
    with pytest.raises(SegmentError, match="frame rate"):
        fps("v.mkv", run=run)


def test_fps_missing_ffprobe_is_a_segment_error():
    with pytest.raises(SegmentError, match="ffprobe is not on PATH"):
        fps("v.mkv", run=_missing)


def test_real_clip_fps(clip):
    assert fps(clip) == FPS
