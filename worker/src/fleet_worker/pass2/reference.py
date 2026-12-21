"""The reference set (ADR 0134): maintainer-approved pass2.json files frozen as versioned copies under
<data>/<chapter>/reference/v<N>/, with a manifest of sha256s. A version is never edited; derived text never leaves
the footage folder. Errors carry ids and codes only."""

import hashlib
import json
import re
import shutil
import time
from pathlib import Path

VERSION = re.compile(r"v([1-9][0-9]{0,3})")


class RefError(Exception):
    pass


def _root(data: Path, chapter: str) -> Path:
    return data / chapter / "reference"


def latest(data: Path, chapter: str) -> str | None:
    root = _root(data, chapter)
    ns = (
        [int(m.group(1)) for p in root.iterdir() if (m := VERSION.fullmatch(p.name))]
        if root.is_dir()
        else []
    )
    return f"v{max(ns)}" if ns else None


def _manifest(data: Path, chapter: str, version: str) -> dict:
    try:
        m = json.loads(
            (_root(data, chapter) / version / "manifest.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        raise RefError(f"manifest_unreadable:{version}") from None
    if not isinstance(m, dict) or not isinstance(m.get("scenes"), dict):
        raise RefError(f"manifest_unreadable:{version}")
    for sid, meta in m["scenes"].items():
        _check_scene(chapter, sid)
        if not isinstance(meta, dict) or not isinstance(meta.get("sha256"), str):
            raise RefError(f"manifest_unreadable:{version}")
    return m


def _check_scene(chapter: str, sid: str) -> None:
    """A scene id is <chapter>-s<digits>: it becomes a file name, so nothing else gets through."""
    if not isinstance(sid, str) or not re.fullmatch(rf"{re.escape(chapter)}-s[0-9]+", sid):
        raise RefError(f"bad_scene:{sid}")


_sleep = time.sleep  # tests replace this so retries do not wait


def _rename(tmp: Path, out: Path, version: str) -> None:
    """Windows can briefly hold handles on just-written files (antivirus, indexer): retry the rename."""
    delay = 0.05
    for attempt in range(5):
        try:
            tmp.rename(out)
            return
        except PermissionError:
            if attempt == 4:
                raise RefError(f"rename_failed:{version}") from None
            _sleep(delay)
            delay *= 2


def freeze(data: Path, chapter: str, scenes: list[str], now: str) -> str:
    if not scenes:
        raise RefError("no_scenes")
    raws: dict[str, bytes] = {}
    for sid in scenes:
        _check_scene(chapter, sid)
    for sid in scenes:
        path = data / sid / "pass2.json"
        try:
            raw = path.read_bytes()
            doc = json.loads(raw)
        except (OSError, ValueError):
            raise RefError(f"unreadable:{sid}") from None
        if not isinstance(doc, dict) or doc.get("producer") != "hand":
            raise RefError(f"not_hand_made:{sid}")
        raws[sid] = raw
    entry = {sid: {"sha256": hashlib.sha256(raw).hexdigest(),
                   "prompt_version": json.loads(raw).get("prompt_version")} for sid, raw in raws.items()}  # fmt: skip
    prev = latest(data, chapter)
    if prev and _manifest(data, chapter, prev)["scenes"] == entry:
        raise RefError(f"unchanged:{prev}")
    version = f"v{int(prev[1:]) + 1}" if prev else "v1"
    out = _root(data, chapter) / version
    # Write beside the final name and rename once complete, so a crash never leaves a half version.
    tmp = _root(data, chapter) / f".tmp-{version}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        for sid, raw in raws.items():
            (tmp / f"{sid}.json").write_bytes(raw)
        manifest = {"version": version, "chapter": chapter, "frozen_at": now, "scenes": entry}
        (tmp / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        _rename(tmp, out, version)  # fails if out exists: a version is never written twice
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return version


def load(data: Path, chapter: str, version: str | None = None) -> dict[str, dict]:
    version = version or latest(data, chapter)
    if version is None:
        raise RefError("no_reference")
    if not VERSION.fullmatch(version):
        raise RefError("bad_version")
    root = _root(data, chapter) / version
    out = {}
    for sid, meta in _manifest(data, chapter, version)["scenes"].items():
        try:
            raw = (root / f"{sid}.json").read_bytes()
        except OSError:
            raise RefError(f"reference_missing:{sid}") from None
        if hashlib.sha256(raw).hexdigest() != meta.get("sha256"):
            raise RefError(f"reference_changed:{sid}")
        out[sid] = json.loads(raw)
    return out
