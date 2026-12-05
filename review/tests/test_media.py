import shutil
import subprocess

import pytest
from fleet_review import media
from fleet_review.media import Media


def test_stop_terminates_the_builders_ffmpeg_and_removes_its_temp_file(tmp_path, monkeypatch):
    import sys
    import time

    real_popen = subprocess.Popen
    procs = []

    def popen(argv, **kw):  # a long-running stand-in for ffmpeg that writes its output file first
        out = argv[-1]
        code = f"import time; open({out!r}, 'wb').write(b'half'); time.sleep(60)"
        p = real_popen([sys.executable, "-c", code], **kw)
        procs.append(p)
        return p

    monkeypatch.setattr(media.subprocess, "Popen", popen)
    m = Media(tmp_path)
    t = m.build_proxies_in_background(
        [(tmp_path / SRC, "a", (10.0, 20.0)), (tmp_path / SRC, "b", (30.0, 40.0))]
    )
    deadline = time.time() + 10
    while time.time() < deadline and not list(m.cache.glob("tmp-*")):
        time.sleep(0.05)
    assert len(procs) == 1 and list(m.cache.glob("tmp-*"))
    m.close()
    t.join(5)
    assert (
        procs[0].poll() is not None and len(procs) == 1
    )  # stopped, and the second job never started
    assert list(m.cache.glob("*")) == []


def test_clean_stale_tmp_removes_only_tmp_files_in_the_cache(tmp_path):
    m = Media(tmp_path, run=fake([]))
    m.cache.mkdir(parents=True)
    (m.cache / "tmp-1.mp4").write_bytes(b"x")
    (m.cache / "abc.mp4").write_bytes(b"x")
    (tmp_path / "tmp-2.mp4").write_bytes(b"x")
    m.clean_stale_tmp()
    assert (
        sorted(p.name for p in m.cache.iterdir()) == ["abc.mp4"]
        and (tmp_path / "tmp-2.mp4").exists()
    )


def test_ffmpeg_runs_outside_the_consoles_ctrl_c(monkeypatch):
    # Ctrl+C reaches every process in the console. ffmpeg cutting a clip for an open page would die
    # with it and its request would print a traceback while the server stops, so ffmpeg gets its own
    # process group (Windows) or session (POSIX), and only the server sees Ctrl+C.
    seen = {}

    class P:
        returncode = 0

        def __init__(self, argv, **kw):
            seen.update(kw)

        def communicate(self, timeout=None):
            return None, b""

    monkeypatch.setattr(media.subprocess, "Popen", P)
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
    a, start = m.preview(tmp_path / "src.mkv", "abc", 10.0, 20.5)
    b, _ = m.preview(tmp_path / "src.mkv", "abc", 10.0, 20.5)
    assert start == 10.0
    assert a == b and a.parent == tmp_path / "review" / "cache" and a.suffix == ".mp4"
    assert len(calls) == 1
    argv = calls[0]
    assert argv[argv.index("-ss") + 1] == "10.000" and argv[argv.index("-t") + 1] == "10.500"
    assert (
        m.preview(tmp_path / "src.mkv", "abc", 10.0, 21.0)[0] != a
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
    out, _ = Media(tmp_path).preview(src, "abc", 1.0, 3.0)
    assert out.stat().st_size > 1000


# --- chapter proxy (ADR 0056) ---

SRC = "src.mkv"
SPAN = (437.97, 900.0)  # start floors to 437.5


def arg(argv, flag):
    return argv[argv.index(flag) + 1]


def test_snap_goes_down_to_the_half_second_grid():
    assert media.snap(437.97) == 437.5
    assert media.snap(438.0) == 438.0
    assert media.snap(0.2) == 0.0


def test_proxy_argv_and_cache_key(tmp_path):
    calls = []
    m = Media(tmp_path, run=fake(calls))
    p = m.build_proxy(tmp_path / SRC, "abc", SPAN)
    argv = calls[0]
    assert arg(argv, "-ss") == "437.500" and arg(argv, "-t") == "462.500"
    assert arg(argv, "-vf") == "scale=-2:540" and arg(argv, "-crf") == "26"
    assert arg(argv, "-g") == "30" and arg(argv, "-keyint_min") == "30"
    assert arg(argv, "-sc_threshold") == "0" and arg(argv, "-r") == "60"
    assert p == m.proxy_path("abc", SPAN) and p.parent == tmp_path / "review" / "cache"
    assert m.build_proxy(tmp_path / SRC, "abc", (437.6, 900.0)) == p  # same grid start, same file
    assert len(calls) == 1
    assert m.proxy_path("abc", (437.97, 950.0)) != p  # a widened span is a new proxy
    assert m.proxy_path("def", SPAN) != p


def test_concurrent_builds_of_one_proxy_run_ffmpeg_once(tmp_path):
    import threading
    import time

    calls = []

    def slow(argv):
        calls.append(argv)
        time.sleep(0.2)
        with open(argv[-1], "wb") as f:
            f.write(b"x")

    m = Media(tmp_path, run=slow)
    ts = [
        threading.Thread(target=m.build_proxy, args=(tmp_path / SRC, "abc", SPAN)) for _ in range(4)
    ]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(calls) == 1


def test_background_builder_runs_jobs_in_order_and_survives_a_failure(tmp_path):
    seen, errors = [], []

    def run(argv):
        seen.append(arg(argv, "-ss"))
        if len(seen) == 1:
            raise subprocess.CalledProcessError(1, argv)
        with open(argv[-1], "wb") as f:
            f.write(b"x")

    m = Media(tmp_path, run=run)
    jobs = [(tmp_path / SRC, "a", (10.0, 20.0)), (tmp_path / SRC, "b", (30.0, 40.0))]
    m.build_proxies_in_background(jobs, on_error=errors.append).join(5)
    assert seen == ["10.000", "30.000"] and len(errors) == 1
    assert m.proxy_path("b", (30.0, 40.0)).exists()


def proxied(tmp_path, calls):
    m = Media(tmp_path, run=fake(calls))
    m.build_proxy(tmp_path / SRC, "abc", SPAN)
    calls.clear()
    return m


def test_preview_is_a_stream_copy_from_the_proxy_with_the_start_snapped(tmp_path):
    calls = []
    m = proxied(tmp_path, calls)
    assert m.window_start("abc", SPAN, 500.97, 530.0) == 500.5
    m.preview(tmp_path / SRC, "abc", 500.97, 530.0, SPAN)
    argv = calls[0]
    assert arg(argv, "-c") == "copy" and "-vf" not in argv and "libx264" not in argv
    assert argv[argv.index("-i") + 1] == str(m.proxy_path("abc", SPAN))
    assert (
        arg(argv, "-ss") == "63.000" and arg(argv, "-t") == "29.500"
    )  # 500.5 - 437.5; 530 - 500.5


def test_second_preview_does_not_rebuild(tmp_path):
    calls = []
    m = proxied(tmp_path, calls)
    a = m.preview(tmp_path / SRC, "abc", 500.97, 530.0, SPAN)
    assert a[1] == 500.5
    assert m.preview(tmp_path / SRC, "abc", 500.97, 530.0, SPAN) == a and len(calls) == 1


def test_preview_falls_back_to_a_540p_encode_without_a_covering_proxy(tmp_path):
    calls = []
    m = Media(tmp_path, run=fake(calls))
    for span in (None, SPAN):  # no span, then a span whose proxy is not built
        assert m.preview(tmp_path / SRC, "abc", 500.97, 530.0, span)[1] == 500.97
    for argv in calls:
        assert arg(argv, "-ss") == "500.970" and argv[argv.index("-i") + 1] == str(tmp_path / SRC)
        assert arg(argv, "-vf") == "scale=-2:540" and arg(argv, "-crf") == "26"
        assert "copy" not in argv
    assert m.window_start("abc", SPAN, 500.97, 530.0) == 500.97


def test_a_preview_served_before_the_proxy_existed_stays_the_same_file_after(tmp_path):
    # One URL must keep naming one file: the browser fetches a video in byte ranges, and ranges from two
    # different cuts decode as a data error (CI review-js, 2026-12-05).
    calls = []
    m = Media(tmp_path, run=fake(calls))
    before = m.preview(tmp_path / SRC, "abc", 500.97, 530.0, SPAN)
    m.build_proxy(tmp_path / SRC, "abc", SPAN)
    assert m.preview(tmp_path / SRC, "abc", 500.97, 530.0, SPAN) == before
    assert m.window_start("abc", SPAN, 500.97, 530.0) == before[1] == 500.97


def test_proxy_that_does_not_cover_the_window_is_not_used(tmp_path):
    calls = []
    m = proxied(tmp_path, calls)
    assert not m.proxy_covers("abc", SPAN, 400.0, 450.0)  # starts before the span
    assert not m.proxy_covers("abc", SPAN, 800.0, 950.0)  # ends after it
    m.preview(tmp_path / SRC, "abc", 400.0, 450.0, SPAN)
    assert "-vf" in calls[0]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg on PATH")
def test_real_copied_slice_starts_at_zero_and_keeps_its_length(tmp_path):
    import json

    src = tmp_path / "src.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=12:size=320x240:rate=60"]
        + ["-f", "lavfi", "-i", "sine=duration=12", "-shortest", "-pix_fmt", "yuv420p", str(src)],
        check=True,
    )
    m = Media(tmp_path)
    m.build_proxy(src, "abc", (2.2, 11.0))  # grid start 2.0
    out, start = m.preview(src, "abc", 4.3, 9.0, (2.2, 11.0))  # snaps to 4.0
    assert start == 4.0
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time"]
        + ["-of", "json", str(out)],
        check=True,
        capture_output=True,
        text=True,
    )
    times = [float(f["pts_time"]) for f in json.loads(probe.stdout)["frames"]]
    assert min(times) == pytest.approx(0.0, abs=1e-3)
    assert abs((max(times) + 1 / 60) - 5.0) <= 1 / 60 + 1e-3  # 9.0 - 4.0 s, within one frame

    # frame-exact: the slice's first frames are the proxy's frames at the snapped offset (4.0 - 2.0 = 2.0 s)
    def md5s(path, *seek):
        r = subprocess.run(
            ["ffmpeg", "-v", "error", *seek, "-i", str(path), "-frames:v", "10", "-an"]
            + ["-f", "framemd5", "-"],
            check=True,
            capture_output=True,
            text=True,
        )
        return [ln.split(",")[-1].strip() for ln in r.stdout.splitlines() if not ln.startswith("#")]

    proxy_frames = md5s(m.proxy_path("abc", (2.2, 11.0)), "-ss", "2.000")
    assert len(proxy_frames) == 10 and md5s(out) == proxy_frames
