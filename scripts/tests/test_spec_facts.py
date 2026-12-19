"""A design spec states what it assumes about the system today, and every such fact cites a real file and line.

Added 2026-12-19 after a spec said briefs would travel through the coordination bucket "like shot descriptions
today": the broker cannot move `derived` data at all, and the claim came from memory. A spec dated on or after
2026-12-19 needs a "## Facts this rests on" table; each row's last cell cites `path:line` or `path:start-end`, the
path exists in the repo and the lines are inside the file. It cannot prove a fact is true, only that it points
somewhere a reviewer can check. Each message is one line and names the spec.
"""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SPEC_DIR = REPO / "docs" / "superpowers" / "specs"
FIRST_DATE = "2026-12-19"
HEADING = "## Facts this rests on"
CITE_RE = re.compile(r"`([\w./-]+\.\w+):(\d+)(?:-(\d+))?`")


def _facts_rows(text: str) -> list[str] | None:
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith(HEADING)]
    if not starts:
        return None
    rows = []
    for line in lines[starts[0] + 1 :]:
        if line.startswith("## "):
            break
        if line.startswith("|") and not re.match(r"^\|[\s|:-]+\|$", line):
            rows.append(line)
    return rows[1:]  # the header row names the columns


def problems(spec_dir: Path, repo: Path) -> list[str]:
    out: list[str] = []
    for spec in sorted(spec_dir.glob("*.md")):
        if spec.name[:10] < FIRST_DATE:
            continue
        rows = _facts_rows(spec.read_text(encoding="utf-8"))
        if not rows:
            out.append(f"{spec.name}: no '{HEADING}' table with at least one fact")
            continue
        for row in rows:
            where = row.strip().strip("|").split("|")[-1]
            cites = CITE_RE.findall(where)
            if not cites:
                out.append(f"{spec.name}: fact cites no `path:line`: {row.strip()[:80]}")
            for path, start, end in cites:
                target = repo / path
                if not target.is_file():
                    out.append(f"{spec.name}: cites {path}, which does not exist")
                    continue
                count = len(target.read_text(encoding="utf-8", errors="replace").splitlines())
                last = int(end or start)
                if not 1 <= int(start) <= last <= count:
                    out.append(
                        f"{spec.name}: cites {path}:{start}{'-' + end if end else ''}, past its {count} lines"
                    )
    return out


def test_specs_cite_their_facts():
    found = problems(SPEC_DIR, REPO)
    assert not found, "\n".join(found)


def _spec(tmp_path: Path, name: str, body: str) -> Path:
    specs = tmp_path / "specs"
    specs.mkdir(exist_ok=True)
    (specs / name).write_text(body, encoding="utf-8")
    (tmp_path / "code.py").write_text("a\nb\nc\n", encoding="utf-8")
    return specs


TABLE = "# X\n\n## Facts this rests on\n\n| Fact | Where |\n|---|---|\n{rows}\n## Next\n"


def test_a_cited_fact_passes(tmp_path):
    specs = _spec(tmp_path, "2026-12-19-x.md", TABLE.format(rows="| it works | `code.py:2-3` |"))
    assert problems(specs, tmp_path) == []


def test_a_spec_without_the_table_fails(tmp_path):
    specs = _spec(tmp_path, "2026-12-20-x.md", "# X\n\nIt works like today.\n")
    assert problems(specs, tmp_path) == [
        f"2026-12-20-x.md: no '{HEADING}' table with at least one fact"
    ]


def test_a_fact_without_a_citation_fails(tmp_path):
    specs = _spec(
        tmp_path, "2026-12-19-x.md", TABLE.format(rows="| it works like today | from memory |")
    )
    assert problems(specs, tmp_path) == [
        "2026-12-19-x.md: fact cites no `path:line`: | it works like today | from memory |"
    ]


def test_a_citation_to_a_missing_file_fails(tmp_path):
    specs = _spec(tmp_path, "2026-12-19-x.md", TABLE.format(rows="| it works | `gone.py:1` |"))
    assert problems(specs, tmp_path) == ["2026-12-19-x.md: cites gone.py, which does not exist"]


def test_a_citation_past_the_end_of_the_file_fails(tmp_path):
    specs = _spec(tmp_path, "2026-12-19-x.md", TABLE.format(rows="| it works | `code.py:2-9` |"))
    assert problems(specs, tmp_path) == ["2026-12-19-x.md: cites code.py:2-9, past its 3 lines"]


def test_specs_before_the_rule_are_exempt(tmp_path):
    specs = _spec(tmp_path, "2026-12-18-x.md", "# X\n\nNo facts table.\n")
    assert problems(specs, tmp_path) == []
