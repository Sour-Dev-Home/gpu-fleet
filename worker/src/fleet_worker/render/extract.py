"""Safe extraction (ADR 0094): a Blender build and a job's scene archive land only inside their folder.

Every entry is checked before anything is written: no absolute path, drive letter, backslash or `..`, and only
plain files and folders, plus, for a Blender build only, symbolic links that stay inside. Python's "data" filter
(3.11.4+) then extracts and checks each link again against what is already on disk, which also catches a chain of
links that a check on names alone would miss."""

import re
import stat
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

_DRIVE = re.compile(r"^[A-Za-z]:")


class UnsafeArchive(Exception):
    """An entry could write outside its folder, or is not a plain file or folder. Safe to print: no entry name."""


def check_name(name: str) -> PurePosixPath:
    if not name or name.startswith("/") or "\\" in name or _DRIVE.match(name) or "\x00" in name:
        raise UnsafeArchive("an entry with an absolute or non-portable path")
    path = PurePosixPath(name)
    if ".." in path.parts:
        raise UnsafeArchive("an entry with .. in its path")
    return path


def _link_stays_inside(member: PurePosixPath, target: str) -> bool:
    if not target or target.startswith("/") or "\\" in target or _DRIVE.match(target):
        return False
    parts = list(member.parent.parts)
    for part in PurePosixPath(target).parts:
        if part == "..":
            if not parts:
                return False
            parts.pop()
        elif part != ".":
            parts.append(part)
    return True


def extract_tar(archive: Path, dest: Path, *, links: bool) -> None:
    """Extract a tar (any compression) into dest. `links`: allow symbolic links that stay inside (Blender builds);
    a job archive allows none. Raises UnsafeArchive before writing anything for a refused entry."""
    if not hasattr(tarfile, "data_filter"):
        raise UnsafeArchive("this Python has no safe tar filter: use Python 3.11.4 or later")
    with tarfile.open(archive, "r:*") as tf:
        members = tf.getmembers()
        for m in members:
            path = check_name(m.name)
            if m.isfile() or m.isdir():
                continue
            if links and m.issym() and _link_stays_inside(path, m.linkname):
                continue
            raise UnsafeArchive(
                "an entry that is not a plain file or folder, or a link that leaves the folder"
            )
        dest.mkdir(parents=True, exist_ok=True)
        try:
            tf.extractall(dest, members=members, filter="data")
        except tarfile.FilterError:
            raise UnsafeArchive("a link that leaves the folder") from None


def extract_zip(archive: Path, dest: Path) -> None:
    """Extract a zip into dest; refuses unsafe names and link entries before writing anything."""
    with zipfile.ZipFile(archive) as zf:
        infos = zf.infolist()
        for info in infos:
            check_name(info.filename)
            if stat.S_ISLNK(info.external_attr >> 16):
                raise UnsafeArchive("a link in a zip archive")
        dest.mkdir(parents=True, exist_ok=True)
        for info in infos:
            zf.extract(info, dest)
