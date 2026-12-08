"""Archive extraction for Blender builds and job archives (ADR 0094): every entry is checked before anything is
written, and nothing lands outside the target folder."""

import io
import stat
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest
from fleet_worker.render.extract import UnsafeArchive, extract_tar, extract_zip


def make_tar(path: Path, entries) -> Path:
    with tarfile.open(path, "w") as tf:
        for e in entries:
            if isinstance(e, tarfile.TarInfo):
                tf.addfile(e)
            else:
                name, data = e
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
    return path


def link(name: str, target: str, kind=tarfile.SYMTYPE) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type, info.linkname = kind, target
    return info


def make_zip(path: Path, entries, link_name: str | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries:
            zf.writestr(name, data)
        if link_name is not None:
            info = zipfile.ZipInfo(link_name)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "target")
    return path


def test_plain_files_and_folders_are_extracted(tmp_path):
    arc = make_tar(tmp_path / "a.tar", [("scene.blend", b"B"), ("tex/wood.png", b"P")])
    extract_tar(arc, tmp_path / "out", links=False)
    assert (tmp_path / "out/scene.blend").read_bytes() == b"B"
    assert (tmp_path / "out/tex/wood.png").read_bytes() == b"P"


@pytest.mark.parametrize("name", ["../evil", "/etc/evil", "a/../../evil", "C:/evil", "a\\..\\evil"])
def test_a_path_outside_the_folder_is_refused_before_anything_is_written(tmp_path, name):
    arc = make_tar(tmp_path / "a.tar", [("first.txt", b"1"), (name, b"x")])
    with pytest.raises(UnsafeArchive):
        extract_tar(arc, tmp_path / "out", links=False)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("kind", [tarfile.SYMTYPE, tarfile.LNKTYPE])
def test_links_are_refused_in_a_job_archive(tmp_path, kind):
    arc = make_tar(tmp_path / "a.tar", [("scene.blend", b"B"), link("tex", "scene.blend", kind)])
    with pytest.raises(UnsafeArchive):
        extract_tar(arc, tmp_path / "out", links=False)
    assert not (tmp_path / "out").exists()


def test_a_device_entry_is_refused(tmp_path):
    dev = tarfile.TarInfo("dev/null")
    dev.type = tarfile.CHRTYPE
    with pytest.raises(UnsafeArchive):
        extract_tar(make_tar(tmp_path / "a.tar", [dev]), tmp_path / "out", links=True)


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlinks need a privilege on Windows; CI runs this"
)
def test_a_build_may_hold_links_that_stay_inside(tmp_path):
    arc = make_tar(
        tmp_path / "b.tar", [("b/lib/libx.so.1", b"L"), link("b/lib/libx.so", "libx.so.1")]
    )
    extract_tar(arc, tmp_path / "out", links=True)
    assert (tmp_path / "out/b/lib/libx.so").read_bytes() == b"L"


@pytest.mark.parametrize("target", ["/etc/passwd", "../../outside", "C:/x"])
def test_a_build_link_that_points_outside_is_refused(tmp_path, target):
    arc = make_tar(tmp_path / "b.tar", [("b/x", b"1"), link("b/evil", target)])
    with pytest.raises(UnsafeArchive):
        extract_tar(arc, tmp_path / "out", links=True)
    assert not (tmp_path / "out").exists()


def test_a_zip_extracts_its_files(tmp_path):
    arc = make_zip(tmp_path / "a.zip", [("top/blender.exe", b"MZ"), ("top/lib/x.dll", b"D")])
    extract_zip(arc, tmp_path / "out")
    assert (tmp_path / "out/top/blender.exe").read_bytes() == b"MZ"


@pytest.mark.parametrize("name", ["../evil", "/evil", "C:/evil", "a\\..\\evil"])
def test_a_zip_path_outside_the_folder_is_refused(tmp_path, name):
    arc = make_zip(tmp_path / "a.zip", [("ok.txt", b"1"), (name, b"x")])
    with pytest.raises(UnsafeArchive):
        extract_zip(arc, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_a_zip_symlink_entry_is_refused(tmp_path):
    arc = make_zip(tmp_path / "a.zip", [("ok.txt", b"1")], link_name="evil")
    with pytest.raises(UnsafeArchive):
        extract_zip(arc, tmp_path / "out")
