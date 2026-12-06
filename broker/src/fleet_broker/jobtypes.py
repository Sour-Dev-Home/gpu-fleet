"""Job types' file layout (ADR 0069, spec section 5): a generic manifest, record and results, with pass 1 as a
named preset that keeps its existing names. Standard library only.

Generic, for a type T in a scope folder (a scene):
    <scope>/T.manifest.tsv  columns id, file, sha256 in any order; others belong to the type and are ignored
    <scope>/T-jobs.json     one entry per manifest id: id, job_id, input_sha256, model, prompt_version,
                            data_class, result_key; merged by job id
    <scope>/T/<id>.json     the results; only files for the current manifest's ids stay
Pass 1 keeps manifest.tsv (fleet-segment shots writes it), pass1-jobs.json (entries keyed by shot and piece) and
pass1/<shot>-<piece>.json, so no data or test moves.
"""

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .manifest import JOB_RECORD, ManifestRow, parse_manifest

TYPE_NAME = re.compile(r"[a-z][a-z0-9]{0,31}")
RESERVED = frozenset({"shots", "review"})  # folders a scene or the data folder already uses
ITEM_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")  # safe as a file name: no dot, no separator
REQUIRED = ("id", "file", "sha256")
_HEX = re.compile(r"[0-9a-f]{64}")
_FILE = re.compile(r"[A-Za-z0-9._/-]{1,255}")


@dataclass(frozen=True)
class Item:
    id: str  # unique in the manifest; the result is <results>/<id>.json
    path: Path  # the input file, inside the scope folder
    sha256: str
    key: dict = field(default_factory=dict)  # the record fields that tie an entry to this item


@dataclass(frozen=True)
class Layout:
    name: str
    manifest: str
    record: str
    results: str
    result_file: re.Pattern
    maker: str  # who writes the manifest, for messages

    def read(self, path: Path) -> list[Item]:
        raise NotImplementedError

    def job_fields(self, item: Item) -> dict:
        """Extra fields for POST /jobs beyond the shared ones."""
        return {}


@dataclass(frozen=True)
class Pass1(Layout):
    """Today's names: the id is <shot, 3 digits>-<piece>, the entry is keyed by shot and piece."""

    def read(self, path: Path) -> list[Item]:
        return [self.item(r) for r in parse_manifest(path)]

    @staticmethod
    def item(row: ManifestRow) -> Item:
        key = {"shot": row.shot, "piece": row.piece}
        return Item(f"{row.shot:03d}-{row.piece}", row.path, row.sha256, key)

    def job_fields(self, item: Item) -> dict:
        return {"shot": item.key["shot"]}  # 1-based, from the manifest (ADR 0052)


@dataclass(frozen=True)
class Generic(Layout):
    def read(self, path: Path) -> list[Item]:
        """The manifest's items, checked. ValueError messages name the line, never file content."""
        try:
            with path.open(encoding="utf-8", newline="") as f:
                lines = list(csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
        except (OSError, UnicodeDecodeError):
            raise ValueError(f"cannot read {path.name}") from None
        header = lines[0] if lines else []
        missing = [c for c in REQUIRED if c not in header]
        if missing or len(set(header)) != len(header):
            raise ValueError(
                f"{path.name} needs the columns {' '.join(REQUIRED)} once each in its header "
                f"(missing: {' '.join(missing) or 'none'})"
            )
        col = {c: header.index(c) for c in REQUIRED}
        items: list[Item] = []
        seen: set[str] = set()
        for n, fields in enumerate(lines[1:], 2):
            if not fields:
                continue
            if len(fields) != len(header):
                raise ValueError(
                    f"{path.name} line {n} has {len(fields)} fields, not {len(header)}"
                )
            item_id, file, sha = (fields[col[c]] for c in REQUIRED)
            if not ITEM_ID.fullmatch(item_id):
                raise ValueError(
                    f"{path.name} line {n}: the id is not safe as a file name "
                    "(a-z, 0-9, '-', '_', up to 63, starting with a letter or digit)"
                )
            if item_id in seen:
                raise ValueError(f"{path.name} line {n}: the id {item_id} is repeated")
            if not _HEX.fullmatch(sha):
                raise ValueError(f"{path.name} line {n}: sha256 is not 64 lowercase hex")
            rel = PurePosixPath(file)
            if not _FILE.fullmatch(file) or rel.is_absolute() or ".." in rel.parts:
                raise ValueError(
                    f"{path.name} line {n}: file must be a relative path inside the scene folder"
                )
            seen.add(item_id)
            items.append(Item(item_id, path.parent.joinpath(*rel.parts), sha, {"id": item_id}))
        if not items:
            raise ValueError(f"{path.name} has no rows")
        return items


PASS1 = Pass1(
    name="pass1",
    manifest="manifest.tsv",
    record=JOB_RECORD,
    results="pass1",
    result_file=re.compile(r"[0-9]{3,4}-[0-9]{1,4}\.json"),  # <shot, 3 digits>-<piece>.json
    maker="fleet-segment",
)


def layout_for(name: str) -> Layout:
    """pass1's preset, or the generic names for any other type."""
    if name == PASS1.name:
        return PASS1
    if not TYPE_NAME.fullmatch(name) or name in RESERVED:
        raise ValueError(
            "a job type is lowercase letters and digits, starting with a letter, up to 32 "
            f"(not {', '.join(sorted(RESERVED))})"
        )
    return Generic(
        name=name,
        manifest=f"{name}.manifest.tsv",
        record=f"{name}-jobs.json",
        results=name,
        result_file=re.compile(ITEM_ID.pattern + r"\.json"),
        maker=name,
    )
