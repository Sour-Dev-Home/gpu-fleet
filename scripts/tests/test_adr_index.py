"""docs/adr/ stays consistent when several branches add ADRs in parallel.

Numbers are unique and contiguous from 0001, and README.md's index table links every ADR
file and only existing files. Each message is one line and names the file.
"""

import re
from collections import defaultdict
from pathlib import Path

ADR_DIR = Path(__file__).resolve().parents[2] / "docs" / "adr"
FILE_RE = re.compile(r"^(\d{4})-.+\.md$")
LINK_RE = re.compile(r"\]\((\d{4}-[^)\s]+\.md)\)")


def problems(adr_dir: Path) -> list[str]:
    out: list[str] = []
    by_number: dict[str, list[str]] = defaultdict(list)
    for p in sorted(adr_dir.glob("*.md")):
        m = FILE_RE.match(p.name)
        if m:
            by_number[m.group(1)].append(p.name)
    for num, names in by_number.items():
        if len(names) > 1:
            out.append(f"ADR number {num} used by several files: {', '.join(names)}")
    nums = sorted(int(n) for n in by_number)
    present = set(nums)
    for n in range(1, (nums[-1] if nums else 0) + 1):
        if n not in present:
            out.append(f"ADR number {n:04d} is missing (gap before {nums[-1]:04d})")
    readme = adr_dir / "README.md"
    linked = set(LINK_RE.findall(readme.read_text(encoding="utf-8")))
    files = {name for names in by_number.values() for name in names}
    for name in sorted(files - linked):
        out.append(f"{name} is not linked from README.md's index")
    for name in sorted(linked - files):
        out.append(f"README.md links {name}, which does not exist")
    return out


def test_adr_numbers_and_index_are_consistent():
    found = problems(ADR_DIR)
    assert not found, "\n".join(found)


def test_detects_duplicate_gap_and_index_drift(tmp_path):
    (tmp_path / "0001-a.md").write_text("x")
    (tmp_path / "0001-b.md").write_text("x")
    (tmp_path / "0003-c.md").write_text("x")
    (tmp_path / "README.md").write_text("| [0001](0001-a.md) | a |\n| [0009](0009-z.md) | z |\n")
    found = problems(tmp_path)
    assert any("0001 used by several files" in m for m in found)
    assert any("0002 is missing" in m for m in found)
    assert any("0003-c.md is not linked" in m for m in found)
    assert any("0009-z.md, which does not exist" in m for m in found)
