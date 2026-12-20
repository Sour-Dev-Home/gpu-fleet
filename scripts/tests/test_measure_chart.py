"""review/tools/measure-chart.mjs (ADR 0120): the HTML for a small CSV holds the series, the peak label and the
reserve line, copes with a missing family column, and the compare view has one bar per run. The Edge step (PNG) is
the maintainer's machine, like capture.mjs; --no-png keeps it out of these tests."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "review" / "tools" / "measure-chart.mjs"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")

HEAD = "timestamp,tree_ws_mb,available_mb,total_mb,process_count,cpu_busy_pct,claude_ws_mb,python_ws_mb,other_ws_mb"
CSV = f"""{HEAD}
2026-12-19T10:00:00.0000000+01:00,100,20000,32000,3,5,400,300,8000
2026-12-19T10:00:30.0000000+01:00,6000,9000,32000,9,80,500,5200,8100
2026-12-19T10:01:00.0000000+01:00,200,15000,32000,4,10,450,400,8000
"""


def render(tmp_path, *files, args=()):
    out = tmp_path / "charts"
    r = subprocess.run(
        ["node", str(TOOL), "--no-png", "--out", str(out), *args, *map(str, files)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    return out


def write(tmp_path, name, text):
    f = tmp_path / name
    f.write_text(text, encoding="utf-8")
    return f


def test_the_chart_has_the_series_the_peak_and_the_reserve(tmp_path):
    out = render(tmp_path, write(tmp_path, "check-full-20261219-100000.csv", CSV))
    html = (out / "check-full-light.html").read_text(encoding="utf-8")
    assert (out / "check-full-dark.html").exists()
    for series in [
        'data-family="python"',
        'data-family="claude"',
        'data-family="other"',
        'data-series="available"',
        'data-series="reserve"',
        'data-series="tree"',
        'data-series="total"',
    ]:
        assert series in html
    # 500 + 5200 + 8100 MB, the stack at its highest: every program on the PC, "other" included
    assert "all programs on the PC: 13.5 GB" in html
    assert "this step: peak 5.9 GB" in html  # tree_ws_mb 6000, its own line and marker
    assert "reserve 4 GB" in html
    assert (
        "total RAM 31.3 GB" in html
    )  # total_mb 32000: the top line, so stack + free is read against it
    assert "physical memory (private working set)" in html  # axis label
    assert "available memory" in html  # legend
    assert (
        "1 min 00 s" in html and "5.9 GB for the step" in html
    )  # title line: duration and the step's peak
    assert "check-full</text>" in html  # the label, without the timestamp
    assert ":\\" not in html and "/Users/" not in html  # no absolute paths


def test_a_missing_family_column_is_left_out_not_a_crash(tmp_path):
    rows = [r.split(",") for r in CSV.strip().splitlines()]
    drop = rows[0].index("python_ws_mb")
    text = "\n".join(
        ",".join(c for i, c in enumerate(r) if i != drop) for r in rows
    )  # python_ws_mb gone everywhere
    out = render(tmp_path, write(tmp_path, "x-20261219-100000.csv", text), args=["--reserve", "6"])
    html = (out / "x-light.html").read_text(encoding="utf-8")
    assert 'data-family="python"' not in html and 'data-family="claude"' in html
    assert "reserve 6 GB" in html


def test_compare_draws_one_bar_per_run_with_cost_and_time(tmp_path):
    a = write(tmp_path, "check-20261219-100000.csv", CSV)
    # b: free memory falls 30000 -> 28000 MB (2.0 GB drop) while its own tree peaks at 6000 (5.9 GB)
    b_csv = (
        CSV.replace(",20000,", ",30000,").replace(",9000,", ",28000,").replace(",15000,", ",29000,")
    )
    b = write(tmp_path, "build-20261219-100100.csv", b_csv)
    out = render(tmp_path, a, b, args=["--compare"])
    html = (out / "compare-light.html").read_text(encoding="utf-8")
    assert html.count("data-run=") == 2
    assert 'data-run="check"' in html and 'data-run="build"' in html
    assert (
        "10.7 GB" in html and "2.0 GB" in html and "in 1 min 00 s" in html
    )  # the drops: 20000-9000, 30000-28000
    assert html.index('data-run="check"') < html.index('data-run="build"')  # biggest cost first


def test_compare_bar_is_the_drop_in_free_memory_and_the_tree_peak_is_secondary(tmp_path):
    # tree peak 6000 MB (5.9 GB) but free memory fell 20000 -> 9000 MB (10.7 GB): MSYS and Docker's VM sit outside the tree
    out = render(tmp_path, write(tmp_path, "check-20261219-100000.csv", CSV), args=["--compare"])
    html = (out / "compare-light.html").read_text(encoding="utf-8")
    bar = float(re.search(r'data-run="check"[^>]*width="([\d.]+)"', html).group(1))
    assert bar > 0
    assert "10.7 GB (11,000 MB)" in html and "own processes: 5.9 GB" in html
    assert "What each step costs the PC in memory" in html
    assert "drop in free physical memory" in html


def test_compare_bar_width_follows_the_drop_not_the_tree_peak(tmp_path):
    # same drop (11000 MB), tree peaks 6000 and 30000 MB: equal bars
    a = write(tmp_path, "a-20261219-100000.csv", CSV)
    b = write(tmp_path, "b-20261219-100100.csv", CSV.replace(",6000,", ",30000,"))
    html = (render(tmp_path, a, b, args=["--compare"]) / "compare-light.html").read_text(
        encoding="utf-8"
    )
    widths = re.findall(r'data-run="[ab]"[^>]*width="([\d.]+)"', html)
    assert len(widths) == 2 and widths[0] == widths[1]


# Under Git Bash, MSYS breaks the Windows parent links, so the step's own tree reads ~0 while free memory really falls.
UNTRACKED = f"""{HEAD}
2026-12-19T10:00:00.0000000+01:00,1,20000,32000,1,5,400,300,8000
2026-12-19T10:00:30.0000000+01:00,4,15900,32000,2,80,500,300,12100
2026-12-19T10:01:00.0000000+01:00,2,19000,32000,1,10,450,300,8000
"""
NOTE = (
    "this step's own processes can't be tracked under Git Bash; the cost is the drop in free memory"
)


def html_of(tmp_path, name, text, args=(), page=None):
    out = render(tmp_path, write(tmp_path, name, text), args=args)
    return (out / (page or name.split("-2026")[0] + "-light.html")).read_text(encoding="utf-8")


def test_a_step_whose_own_processes_cannot_be_tracked_is_costed_by_the_free_memory_drop(tmp_path):
    html = html_of(tmp_path, "mod-check-20261219-100000.csv", UNTRACKED)
    assert (
        "this step: cost 4.0 GB (4,100 MB)" in html
    )  # 20000 - 15900 = 4100 MB, GiB and the MB the ADRs quote
    assert (
        ", cost 4.0 GB (4,100 MB), the drop in free memory; the PC never below" in html
    )  # title line
    assert NOTE in html
    assert "peak 4 MB" not in html and "this step: peak" not in html
    assert 'data-series="tree"' not in html  # the flat line near zero would mislead


def test_a_normal_csv_keeps_the_peak_label_and_has_no_note(tmp_path):
    html = html_of(tmp_path, "check-20261219-100000.csv", CSV)
    assert "this step: peak 5.9 GB" in html and NOTE not in html


def test_cost_option_forces_either_reading(tmp_path):
    html = html_of(tmp_path, "mod-check-20261219-100000.csv", UNTRACKED, args=["--cost", "tree"])
    assert "this step: peak 4 MB" in html and NOTE not in html
    html = html_of(tmp_path, "check-20261219-100000.csv", CSV, args=["--cost", "free-drop"])
    assert "this step: cost 10.7 GB" in html and NOTE in html


def test_compare_says_not_tracked_instead_of_a_near_zero_own_peak(tmp_path):
    html = html_of(
        tmp_path,
        "mod-check-20261219-100000.csv",
        UNTRACKED,
        args=["--compare"],
        page="compare-light.html",
    )
    assert (
        "4.0 GB" in html
        and "own processes: not tracked" in html
        and "own processes: 4 MB" not in html
    )


def csv_with(drop_mb, tree_mb):
    """Free memory 20000 -> 20000 - drop_mb -> 20000, and the tree peaking at tree_mb."""
    return f"""{HEAD}
2026-12-19T10:00:00.0000000+01:00,0,20000,32000,1,5,400,300,8000
2026-12-19T10:00:30.0000000+01:00,{tree_mb},{20000 - drop_mb},32000,2,80,500,300,8000
2026-12-19T10:01:00.0000000+01:00,0,20000,32000,1,10,450,300,8000
"""


@pytest.mark.parametrize(
    ("drop_mb", "tree_mb", "untracked"),
    [
        (512, 1, True),  # the floor itself counts
        (511, 1, False),  # one MB under it does not
        (1000, 100, False),  # tree exactly 10% of the drop: tracked
        (1000, 99, True),  # just under 10%: untracked
    ],
)
def test_the_untracked_rule_boundaries(tmp_path, drop_mb, tree_mb, untracked):
    html = html_of(tmp_path, "b-20261219-100000.csv", csv_with(drop_mb, tree_mb))
    assert (NOTE in html) is untracked
    assert ("this step: peak" not in html) is untracked


@pytest.mark.parametrize("args", [["--cost", "bogus"], ["--cost"]])
def test_a_bad_cost_option_fails_with_a_message(tmp_path, args):
    f = write(tmp_path, "x-20261219-100000.csv", CSV)
    r = subprocess.run(
        ["node", str(TOOL), "--no-png", "--out", str(tmp_path / "o"), str(f), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert r.returncode != 0 and "--cost is auto, tree or free-drop" in r.stderr


def test_without_a_tree_column_the_note_does_not_blame_git_bash(tmp_path):
    rows = [r.split(",") for r in UNTRACKED.strip().splitlines()]
    i = rows[0].index("tree_ws_mb")
    text = "\n".join(",".join(c for j, c in enumerate(r) if j != i) for r in rows)
    html = html_of(tmp_path, "old-20261219-100000.csv", text)
    assert "this step's own processes weren't tracked; the cost is the drop in free memory" in html
    assert "Git Bash" not in html and "this step: cost 4.0 GB (4,100 MB)" in html
    cmp_html = html_of(
        tmp_path, "old-20261219-100000.csv", text, args=["--compare"], page="compare-light.html"
    )
    assert "own processes: not tracked" in cmp_html and "Git Bash" not in cmp_html


def test_an_older_csv_without_total_ram_still_draws(tmp_path):
    text = "\n".join(r.replace(",32000", "") for r in CSV.strip().splitlines()).replace(
        ",total_mb", ""
    )
    out = render(tmp_path, write(tmp_path, "old-20261219-100000.csv", text))
    html = (out / "old-light.html").read_text(encoding="utf-8")
    assert 'data-series="total"' not in html and 'data-series="available"' in html
