import shutil
import subprocess

import pytest
from fleet_review import media
from fleet_review.media import Media


def test_ffmpeg_runs_outside_the_consoles_ctrl_c(monkeypatch):
    # Ctrl+C reaches every process in the console. ffmpeg cutting a clip for an open page would die
    # with it and its request would print a traceback while the server stops, so ffmpeg gets its own
    # process group (Windows) or session (POSIX), and only the server sees Ctrl+C.
    seen = {}
    monkeypatch.setattr(media.subprocess, "run", lambda argv, **kw: seen.update(kw))
    media._ffmpeg(["ffmpeg"])
    if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        assert seen["creationflags"] & subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        assert seen["start_new_session"] is True


def fake(calls):
    def run(argv):
        calls.append(argv)
        with open(argv[-1], "wb") as f:
            f.write(b"x" * 100)

    return run


def test_preview_is_cut_once_and_cached(tmp_path):
    calls = []
    m = Media(tmp_path, run=fake(calls))
    a = m.preview(tmp_path / "src.mkv", "abc", 10.0, 20.5)
    b = m.preview(tmp_path / "src.mkv", "abc", 10.0, 20.5)
    assert a == b and a.parent == tmp_path / "review" / "cache" and a.suffix == ".mp4"
    assert len(calls) == 1
    argv = calls[0]
    assert argv[argv.index("-ss") + 1] == "10.000" and argv[argv.index("-t") + 1] == "10.500"
    assert (
        m.preview(tmp_path / "src.mkv", "abc", 10.0, 21.0) != a
    )  # a different window is a different file


def test_preview_has_a_keyframe_every_half_second(tmp_path):
    # Frame steps seek; the browser decodes from the previous keyframe, so keyframes must be dense.
    calls = []
    Media(tmp_path, run=fake(calls)).preview(tmp_path / "src.mkv", "abc", 10.0, 20.5)
    argv = calls[0]
    assert argv[argv.index("-g") + 1] == "30" and argv[argv.index("-keyint_min") + 1] == "30"


def test_bad_windows_are_refused(tmp_path):
    m = Media(tmp_path, run=fake([]))
    for start, end in [(-1.0, 5.0), (5.0, 5.0), (0.0, 601.0)]:
        with pytest.raises(ValueError):
            m.preview(tmp_path / "src.mkv", "abc", start, end)


def test_a_failed_cut_leaves_no_cache_file(tmp_path):
    def broken(argv):
        with open(argv[-1], "wb") as f:
            f.write(b"half")
        raise subprocess.CalledProcessError(1, argv)

    m = Media(tmp_path, run=broken)
    with pytest.raises(subprocess.CalledProcessError):
        m.preview(tmp_path / "src.mkv", "abc", 1.0, 2.0)
    assert list((tmp_path / "review" / "cache").glob("*.mp4")) == []


def test_frame_is_a_cached_jpeg(tmp_path):
    calls = []
    m = Media(tmp_path, run=fake(calls))
    p = m.frame(tmp_path / "src.mkv", "abc", 12.25)
    assert (
        p.suffix == ".jpg" and m.frame(tmp_path / "src.mkv", "abc", 12.25) == p and len(calls) == 1
    )


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg on PATH")
def test_real_ffmpeg_cut(tmp_path):
    src = tmp_path / "src.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=4:size=160x120:rate=10",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=4",
            "-shortest",
            str(src),
        ],
        check=True,
    )
    out = Media(tmp_path).preview(src, "abc", 1.0, 3.0)
    assert out.stat().st_size > 1000
