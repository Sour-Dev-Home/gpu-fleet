"""scripts/cut-clip.ps1 (Q156): shots become audio-free 720p H.264 clips named by their SHA-256, long shots are
split with 1 s overlap, and footage never lands under the repo. Run for real under PowerShell; the cuts need
ffmpeg (a tiny synthetic lavfi video) and skip cleanly without it."""

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "cut-clip.ps1"
PWSH = shutil.which("pwsh") or shutil.which("powershell")
FFMPEG = shutil.which("ffmpeg")

pytestmark = pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")


def cut(arguments: str, env: dict | None = None):
    return subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-Command", f"& '{SCRIPT}' {arguments}"],
        capture_output=True,
        text=True,
        check=False,
        env=env or os.environ,
    )


def outputs(proc) -> list[tuple[Path, str]]:
    return [
        (Path(path), sha)
        for path, _, sha in (line.partition("\t") for line in proc.stdout.splitlines() if line)
    ]


def probe(path: Path) -> str:
    """ffmpeg's description of the file (its stream lines are on stderr)."""
    return subprocess.run(
        [FFMPEG, "-hide_banner", "-i", str(path)], capture_output=True, text=True, check=False
    ).stderr


@pytest.fixture(scope="module")
def source(tmp_path_factory) -> Path:
    """65 s of test pattern WITH an audio track, in a file whose name is a 'title'."""
    path = tmp_path_factory.mktemp("src") / "Secret Title Chapter 1.mp4"
    subprocess.run(
        [
            FFMPEG, "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=65:size=320x180:rate=10",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=65",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path),
        ],
        check=True,
    )  # fmt: skip
    return path


@needs_ffmpeg
def test_a_short_shot_is_one_clip_named_by_its_sha256_with_no_audio_at_720p(source, tmp_path):
    out = tmp_path / "clips"
    proc = cut(f"-Source '{source}' -Start 3 -Duration 5 -OutDir '{out}'")
    assert proc.returncode == 0, proc.stderr
    ((path, sha),) = outputs(proc)
    assert path.parent == out and path.name == f"{sha}.mp4"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == sha
    info = probe(path)
    assert "Audio:" not in info
    assert "yuv420p" in info and re.search(r"x720\b", info)
    assert re.search(r"Duration: 00:00:0[45]\.", info)
    assert [p.name for p in out.iterdir()] == [path.name]  # no temp file left behind


@needs_ffmpeg
def test_the_source_title_never_reaches_a_name_or_the_output(source, tmp_path):
    proc = cut(f"-Source '{source}' -Start 0 -Duration 2 -OutDir '{tmp_path / 'c'}'")
    assert proc.returncode == 0, proc.stderr
    assert "Secret" not in proc.stdout and "Title" not in proc.stdout
    assert all("Secret" not in p.name for p, _ in outputs(proc))


@needs_ffmpeg
def test_a_shot_over_30_s_is_split_into_pieces_of_at_most_30_s_overlapping_by_1_s(source, tmp_path):
    proc = cut(f"-Source '{source}' -Start 0 -Duration 65 -OutDir '{tmp_path / 'c'}'")
    assert proc.returncode == 0, proc.stderr
    pieces = outputs(proc)
    assert len(pieces) == 3  # 0-30, 29-59, 58-65
    seconds = []
    for path, _ in pieces:
        m = re.search(r"Duration: 00:(\d\d):(\d\d\.\d\d)", probe(path))
        seconds.append(int(m[1]) * 60 + float(m[2]))
    assert [round(s) for s in seconds] == [30, 30, 7]
    assert len({sha for _, sha in pieces}) == 3  # different content, different names


@needs_ffmpeg
def test_a_shot_of_exactly_30_s_is_not_split(source, tmp_path):
    proc = cut(f"-Source '{source}' -Start 0 -Duration 30 -OutDir '{tmp_path / 'c'}'")
    assert len(outputs(proc)) == 1


def test_it_refuses_an_output_dir_inside_the_repo_and_creates_nothing(tmp_path):
    src = tmp_path / "v.mp4"
    src.write_bytes(b"x")
    inside = ROOT / "footage-cut-test-dir"
    try:
        proc = cut(f"-Source '{src}' -Start 0 -Duration 5 -OutDir '{inside}'")
        assert proc.returncode != 0
        assert "inside the repository" in proc.stderr
        assert not inside.exists()
    finally:
        shutil.rmtree(inside, ignore_errors=True)


def test_it_refuses_a_relative_dir_that_resolves_into_the_repo(tmp_path):
    src = tmp_path / "v.mp4"
    src.write_bytes(b"x")
    name = "footage-cut-relative-test-dir"
    try:
        proc = subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-Command",
             f"& '{SCRIPT}' -Source '{src}' -Start 0 -Duration 5 -OutDir '{name}'"],
            capture_output=True, text=True, check=False, cwd=ROOT,
        )  # fmt: skip
        assert proc.returncode != 0 and "inside the repository" in proc.stderr
        assert not (ROOT / name).exists()
    finally:
        shutil.rmtree(ROOT / name, ignore_errors=True)  # a broken guard would have made it


def test_it_says_so_clearly_when_ffmpeg_is_missing(tmp_path):
    src = tmp_path / "v.mp4"
    src.write_bytes(b"x")
    bare = {**os.environ, "PATH": str(Path(PWSH).parent)}  # no ffmpeg on this PATH
    bare.pop("Path", None)
    proc = cut(f"-Source '{src}' -Start 0 -Duration 5 -OutDir '{tmp_path / 'c'}'", env=bare)
    assert proc.returncode != 0
    assert "ffmpeg was not found" in proc.stderr and "winget install" in proc.stderr
    assert not (tmp_path / "c").exists()


def test_a_missing_source_is_refused(tmp_path):
    proc = cut(f"-Source '{tmp_path / 'nope.mp4'}' -Start 0 -Duration 5 -OutDir '{tmp_path / 'c'}'")
    assert proc.returncode != 0 and "not found" in proc.stderr
