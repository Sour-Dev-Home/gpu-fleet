import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import CONFIRMED, fake_cut, write_chapter
from fleet_segment import cutting
from fleet_segment.cutting import ShotTools, cut_chapter, cut_clip
from fleet_segment.edges import Edges
from fleet_segment.pipeline import sha256_file
from fleet_segment.shots import parse_manifest, window
from fleet_segment.table import SegmentError


def tools(calls, cuts=(14.5,), fps=30.0):
    def edges(video, lo, hi):
        calls.append(("edges", lo, hi))
        return Edges((), tuple(cuts))

    return ShotTools(edges, lambda v: fps, fake_cut(calls), sha256_file)


def rows_of(data, scene="ch1-s001"):
    return parse_manifest((data / scene / "manifest.tsv").read_text(encoding="utf-8"))


def test_a_confirmed_scene_is_cut_into_numbered_shots(tmp_path):
    write_chapter(tmp_path)
    calls = []
    report = cut_chapter(tmp_path, "ch1", [], tools(calls))
    assert report["scenes"] == [
        {"scene": "ch1-s001", "shots": 2, "pieces": 3, "cut": 3, "reused": 0, "recut": False}
    ]
    rows = rows_of(tmp_path)
    assert [(r.shot, r.piece, r.start, r.length) for r in rows] == [
        (1, 1, 10.0, 4.5),
        (2, 1, 14.5, 30.0),
        (2, 2, 43.5, 2.0),
    ]
    for r in rows:
        assert sha256_file(tmp_path / "ch1-s001" / r.file) == r.sha256


def test_an_unconfirmed_scene_is_skipped_with_the_reason(tmp_path):
    write_chapter(tmp_path)
    report = cut_chapter(tmp_path, "ch1", [], tools([]))
    assert report["skipped"] == [{"scene": "ch1-s002", "reason": "not confirmed in fleet-review"}]
    assert not (tmp_path / "ch1-s002").exists()


def test_an_unknown_scene_flag_is_skipped(tmp_path):
    write_chapter(tmp_path)
    report = cut_chapter(tmp_path, "ch1", ["ch1-s009"], tools([]))
    assert report["scenes"] == []
    assert report["skipped"] == [{"scene": "ch1-s009", "reason": "not confirmed in fleet-review"}]


def test_a_scene_id_that_is_not_a_counter_id_is_skipped(tmp_path):
    write_chapter(tmp_path)
    report = cut_chapter(tmp_path, "ch1", ["../escape"], tools([]))
    assert report["skipped"][0]["reason"] == "not a counter id such as ch1-s007"
    assert not (tmp_path.parent / "escape").exists()


def test_cuts_come_from_the_confirmed_window_not_the_machine_one(tmp_path):
    # placed 12-40, confirmed 10-45.5; a cut at 11 lies outside the machine window
    write_chapter(tmp_path)
    calls = []
    cut_chapter(tmp_path, "ch1", [], tools(calls, cuts=(11.0,)))
    assert ("edges", 10.0, 45.5) in calls
    assert [(r.shot, r.start) for r in rows_of(tmp_path) if r.piece == 1] == [(1, 10.0), (2, 11.0)]


def test_rerun_with_an_unchanged_window_reuses_every_clip(tmp_path):
    write_chapter(tmp_path)
    cut_chapter(tmp_path, "ch1", [], tools([]))
    before = (tmp_path / "ch1-s001" / "manifest.tsv").read_text(encoding="utf-8")
    calls = []
    report = cut_chapter(tmp_path, "ch1", [], tools(calls))
    assert calls == []  # no scdet, no ffmpeg
    assert report["scenes"] == [
        {"scene": "ch1-s001", "shots": 2, "pieces": 3, "cut": 0, "reused": 3, "recut": False}
    ]
    assert (tmp_path / "ch1-s001" / "manifest.tsv").read_text(encoding="utf-8") == before


def test_a_missing_or_damaged_clip_alone_is_recut(tmp_path):
    write_chapter(tmp_path)
    cut_chapter(tmp_path, "ch1", [], tools([]))
    first, second, _ = rows_of(tmp_path)
    (tmp_path / "ch1-s001" / first.file).unlink()
    (tmp_path / "ch1-s001" / second.file).write_bytes(b"damaged")
    calls = []
    report = cut_chapter(tmp_path, "ch1", [], tools(calls))
    assert [c for c in calls if c[0] == "cut"] == [("cut", 10.0, 4.5), ("cut", 14.5, 30.0)]
    assert report["scenes"][0]["cut"] == 2 and report["scenes"][0]["reused"] == 1


def test_a_changed_window_cuts_again_and_drops_stale_state(tmp_path):
    write_chapter(tmp_path)
    cut_chapter(tmp_path, "ch1", [], tools([]))
    folder = tmp_path / "ch1-s001"
    old_last = rows_of(tmp_path)[-1]
    (folder / "pass1-jobs.json").write_text('{"scene": "ch1-s001", "jobs": []}', encoding="utf-8")
    (folder / "pass1").mkdir()
    (folder / "pass1" / "001-1.json").write_text("{}", encoding="utf-8")
    write_chapter(tmp_path, confirmed=[{**CONFIRMED[0], "end": 40.0}])
    calls = []
    report = cut_chapter(tmp_path, "ch1", [], tools(calls))
    assert report["scenes"][0]["recut"] is True
    assert ("edges", 10.0, 40.0) in calls
    assert window(rows_of(tmp_path)) == (10.0, 40.0)
    assert not (folder / old_last.file).exists()  # a clip no row names
    assert not (folder / "pass1-jobs.json").exists() and not (folder / "pass1").exists()
    assert sorted(p.name for p in (folder / "shots").iterdir()) == sorted(
        r.file.removeprefix("shots/") for r in rows_of(tmp_path)
    )


def test_a_recut_that_fails_midway_has_already_dropped_the_old_pass1_state(tmp_path):
    # pass1 results describe the old shots: they must not outlive the old window, even if a cut fails
    write_chapter(tmp_path)
    cut_chapter(tmp_path, "ch1", [], tools([]))
    folder = tmp_path / "ch1-s001"
    (folder / "pass1-jobs.json").write_text("{}", encoding="utf-8")
    (folder / "pass1").mkdir()
    write_chapter(tmp_path, confirmed=[{**CONFIRMED[0], "end": 40.0}])

    def broken(video, start, length, out_dir):
        raise SegmentError("ffmpeg could not cut the video at 10.0 s")

    with pytest.raises(SegmentError, match="^ch1-s001: "):
        cut_chapter(
            tmp_path, "ch1", [], ShotTools(tools([]).edges, lambda v: 30.0, broken, sha256_file)
        )
    assert not (folder / "pass1-jobs.json").exists() and not (folder / "pass1").exists()


def test_a_recut_deletes_only_unnamed_clips_inside_the_scene_folder(tmp_path):
    write_chapter(tmp_path)
    cut_chapter(tmp_path, "ch1", [], tools([]))
    folder = tmp_path / "ch1-s001"
    (folder / "notes.txt").write_text("kept", encoding="utf-8")
    (folder / "shots" / "notes.txt").write_text("kept", encoding="utf-8")
    neighbour = tmp_path / "ch1-s002" / "shots"
    neighbour.mkdir(parents=True)
    (neighbour / ("0" * 64 + ".mp4")).write_bytes(b"another scene's clip")
    write_chapter(tmp_path, confirmed=[{**CONFIRMED[0], "end": 40.0}])
    cut_chapter(tmp_path, "ch1", ["ch1-s001"], tools([]))
    assert (folder / "notes.txt").is_file() and (folder / "shots" / "notes.txt").is_file()
    assert (neighbour / ("0" * 64 + ".mp4")).is_file()
    assert (tmp_path / "v.mkv").is_file()


def test_a_rerun_sweeps_clips_its_manifest_does_not_name(tmp_path):
    # a crash between the manifest write and the clean-up, or a leaked temp file, leaves these
    write_chapter(tmp_path)
    cut_chapter(tmp_path, "ch1", [], tools([]))
    shots = tmp_path / "ch1-s001" / "shots"
    (shots / ("f" * 64 + ".mp4")).write_bytes(b"orphan")
    (shots / ".cut-0123.mp4").write_bytes(b"half")
    cut_chapter(tmp_path, "ch1", [], tools([]))
    assert sorted(p.name for p in shots.iterdir()) == sorted(
        r.file.removeprefix("shots/") for r in rows_of(tmp_path)
    )


def test_a_file_system_error_is_one_sentence_naming_the_scene_not_the_path(tmp_path, monkeypatch):
    write_chapter(tmp_path)
    cut_chapter(tmp_path, "ch1", [], tools([]))
    folder = tmp_path / "ch1-s001"
    (folder / "pass1").mkdir()
    write_chapter(tmp_path, confirmed=[{**CONFIRMED[0], "end": 40.0}])

    def denied(path, *a, **k):
        raise PermissionError(13, "Access is denied", str(Path(path) / "001-1.json"))

    monkeypatch.setattr(cutting.shutil, "rmtree", denied)
    with pytest.raises(SegmentError) as e:
        cut_chapter(tmp_path, "ch1", [], tools([]))
    assert str(e.value) == "ch1-s001: could not read, write or delete 001-1.json (Access is denied)"
    assert str(tmp_path) not in str(e.value)


def test_a_hand_cut_manifest_is_left_alone(tmp_path):
    write_chapter(tmp_path)
    folder = tmp_path / "ch1-s001"
    folder.mkdir()
    old = "shot\tstart\tlength\tsha256\tfile\n001\t10.000\t35.500\tx\ty\n"
    (folder / "manifest.tsv").write_text(old, encoding="utf-8")
    calls = []
    report = cut_chapter(tmp_path, "ch1", [], tools(calls))
    assert report["scenes"] == [] and calls == []
    assert "move manifest.tsv aside" in report["skipped"][0]["reason"]
    assert (folder / "manifest.tsv").read_text(encoding="utf-8") == old


def test_a_hand_cut_scene_keeps_its_clips_and_pass1_state(tmp_path):
    write_chapter(tmp_path)
    folder = tmp_path / "ch1-s001"
    (folder / "shots").mkdir(parents=True)
    (folder / "shots" / "001.mp4").write_bytes(b"hand cut")
    (folder / "pass1-jobs.json").write_text("{}", encoding="utf-8")
    (folder / "pass1").mkdir()
    (folder / "manifest.tsv").write_text("shot\tstart\tlength\tsha256\tfile\n", encoding="utf-8")
    cut_chapter(tmp_path, "ch1", [], tools([]))
    assert (folder / "shots" / "001.mp4").read_bytes() == b"hand cut"
    assert (folder / "pass1-jobs.json").is_file() and (folder / "pass1").is_dir()


LINK_REASON = (
    "is a link or a cloud placeholder (reparse point): shots are only cut into real folders"
)


def _link(link: Path, target: Path) -> None:
    """A directory symlink, or on Windows without the symlink right a junction."""
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        p = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            check=False,
        )
        if p.returncode != 0:
            pytest.skip("cannot make a directory link here")


@pytest.mark.parametrize("part", ["shots", "pass1"])
def test_a_linked_shots_or_pass1_folder_is_never_followed(tmp_path, part):
    data = tmp_path / "data"
    data.mkdir()
    write_chapter(data)
    cut_chapter(data, "ch1", [], tools([]))
    folder = data / "ch1-s001"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / ("1" * 64 + ".mp4")).write_bytes(b"not ours")
    if part == "shots":
        shutil.rmtree(folder / "shots")
    _link(folder / part, outside)
    write_chapter(data, confirmed=[{**CONFIRMED[0], "end": 40.0}])
    calls = []
    report = cut_chapter(data, "ch1", [], tools(calls))
    assert report["scenes"] == [] and calls == []
    assert report["skipped"][0] == {
        "scene": "ch1-s001",
        "reason": f"{part} {LINK_REASON}",
    }
    assert [p.name for p in outside.iterdir()] == ["1" * 64 + ".mp4"]


def test_a_linked_scene_folder_is_never_followed(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    write_chapter(data)
    outside = tmp_path / "outside"
    outside.mkdir()
    _link(data / "ch1-s001", outside)
    report = cut_chapter(data, "ch1", [], tools([]))
    assert report["skipped"][0] == {
        "scene": "ch1-s001",
        "reason": f"ch1-s001 {LINK_REASON}",
    }
    assert list(outside.iterdir()) == []


def test_no_confirmed_borders_is_a_segment_error(tmp_path):
    write_chapter(tmp_path)
    (tmp_path / "ch1" / "borders.confirmed.json").unlink()
    with pytest.raises(SegmentError, match="fleet-review export"):
        cut_chapter(tmp_path, "ch1", [], tools([]))


def test_borders_without_a_video_is_a_segment_error(tmp_path):
    write_chapter(tmp_path, source=None)
    with pytest.raises(SegmentError, match="source"):
        cut_chapter(tmp_path, "ch1", [], tools([]))


def test_a_bad_window_names_the_scene(tmp_path):
    write_chapter(tmp_path, confirmed=[{**CONFIRMED[0], "end": 10.0}])
    with pytest.raises(SegmentError, match="^ch1-s001: "):
        cut_chapter(tmp_path, "ch1", [], tools([]))


def test_cut_clip_runs_ffmpeg_with_the_cut_clip_ps1_encoding(tmp_path):
    seen = []

    def run(argv, **kw):
        seen.append(argv)
        Path(argv[-1]).write_bytes(b"encoded")
        return SimpleNamespace(returncode=0, stderr="")

    sha = cut_clip(tmp_path / "v.mkv", 83.5, 12.0, tmp_path / "shots", run=run)
    argv = seen[0]
    assert argv[argv.index("-ss") + 1] == "83.500" and argv[argv.index("-t") + 1] == "12.000"
    joined = " ".join(argv)
    for part in (
        "-an",
        "-vf scale=-2:720",
        "-c:v libx264",
        "-crf 23",
        "-preset veryfast",
        "-pix_fmt yuv420p",
        "-movflags +faststart",
    ):
        assert part in joined
    assert (tmp_path / "shots" / f"{sha}.mp4").read_bytes() == b"encoded"
    assert [p.name for p in (tmp_path / "shots").iterdir()] == [f"{sha}.mp4"]


def test_cut_clip_replaces_a_damaged_file_of_the_same_name(tmp_path):
    def run(argv, **kw):
        Path(argv[-1]).write_bytes(b"encoded")
        return SimpleNamespace(returncode=0, stderr="")

    sha = cut_clip(tmp_path / "v.mkv", 1.0, 1.0, tmp_path / "shots", run=run)
    (tmp_path / "shots" / f"{sha}.mp4").write_bytes(b"damaged")
    assert cut_clip(tmp_path / "v.mkv", 1.0, 1.0, tmp_path / "shots", run=run) == sha
    assert sha256_file(tmp_path / "shots" / f"{sha}.mp4") == sha
    assert [p.name for p in (tmp_path / "shots").iterdir()] == [f"{sha}.mp4"]


def test_cut_clip_keeps_a_healthy_clip_that_may_be_open(tmp_path, monkeypatch):
    def run(argv, **kw):
        Path(argv[-1]).write_bytes(b"encoded")
        return SimpleNamespace(returncode=0, stderr="")

    sha = cut_clip(tmp_path / "v.mkv", 1.0, 1.0, tmp_path / "shots", run=run)

    def held_open(src, dst):  # Windows: a player holds the clip
        raise PermissionError(13, "Access is denied", str(dst))

    monkeypatch.setattr(cutting.os, "replace", held_open)
    assert cut_clip(tmp_path / "v.mkv", 1.0, 1.0, tmp_path / "shots", run=run) == sha
    assert [p.name for p in (tmp_path / "shots").iterdir()] == [f"{sha}.mp4"]


def test_cut_clip_interrupted_leaves_no_temp_file(tmp_path, monkeypatch):
    def run(argv, **kw):
        Path(argv[-1]).write_bytes(b"encoded")
        return SimpleNamespace(returncode=0, stderr="")

    def interrupted(path):
        raise KeyboardInterrupt

    monkeypatch.setattr(cutting, "sha256_file", interrupted)
    with pytest.raises(KeyboardInterrupt):
        cut_clip(tmp_path / "v.mkv", 1.0, 1.0, tmp_path / "shots", run=run)
    assert list((tmp_path / "shots").iterdir()) == []


def test_cut_clip_failure_leaves_no_temp_file_and_names_no_file(tmp_path):
    def run(argv, **kw):
        Path(argv[-1]).write_bytes(b"half")
        return SimpleNamespace(returncode=1, stderr="boom")

    with pytest.raises(SegmentError) as e:
        cut_clip(tmp_path / "Secret Title.mkv", 1.0, 1.0, tmp_path / "shots", run=run)
    assert "Secret" not in str(e.value)
    assert list((tmp_path / "shots").iterdir()) == []


@pytest.fixture(scope="module")
def pattern(tmp_path_factory):
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("ffmpeg is not on PATH")
    out = tmp_path_factory.mktemp("pattern") / "pattern.mkv"
    argv = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=3"]
    argv += [
        "-f",
        "lavfi",
        "-i",
        "sine=d=3",
        "-c:v",
        "libx264",
        "-c:a",
        "aac",
        "-shortest",
        str(out),
    ]
    subprocess.run(argv, check=True)
    return out


def test_real_cut_is_h264_720p_yuv420p_without_audio(pattern, tmp_path):
    sha = cut_clip(pattern, 1.0, 1.0, tmp_path / "shots")
    clip = tmp_path / "shots" / f"{sha}.mp4"
    assert sha256_file(clip) == sha
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,height,pix_fmt"]
        + ["-of", "json", str(clip)],
        capture_output=True,
        text=True,
        check=True,
    )
    streams = json.loads(probe.stdout)["streams"]
    assert [(s["codec_type"], s["codec_name"], s["height"], s["pix_fmt"]) for s in streams] == [
        ("video", "h264", 720, "yuv420p")
    ]


def test_a_confirmed_leftover_scene_is_cut(tmp_path):
    # guard: the cutter keys on the confirmed window and a counter id, so an x id needs no special case
    confirmed = [{"scene": "ch1-x001", "kind": "leftover", "start": 10.0, "end": 45.5}]
    write_chapter(tmp_path, confirmed=confirmed, placed=[])
    report = cut_chapter(tmp_path, "ch1", [], tools([]))
    assert [s["scene"] for s in report["scenes"]] == ["ch1-x001"]


def test_each_scene_cut_is_reported_when_asked(tmp_path, monkeypatch, capsys):
    write_chapter(tmp_path)
    monkeypatch.setenv("FLEET_PROGRESS", "1")
    cut_chapter(tmp_path, "ch1", [], tools([]))
    assert capsys.readouterr().out.splitlines() == [
        '::progress {"step": "cut", "done": 0, "total": 2, "item": "ch1-s001"}',
        '::progress {"step": "cut", "done": 1, "total": 2, "item": "ch1-s002"}',
        '::progress {"step": "cut", "done": 2, "total": 2, "item": ""}',
    ]
