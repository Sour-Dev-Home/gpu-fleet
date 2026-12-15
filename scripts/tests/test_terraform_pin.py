"""CI runs one named Terraform and only providers a committed lock file names (ADR 0108)."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")


def tracked(pattern: str) -> set[str]:
    out = subprocess.run(
        ["git", "ls-files", pattern], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return set(out.stdout.splitlines())


def test_every_setup_terraform_names_an_exact_version():
    steps = re.findall(r"uses: hashicorp/setup-terraform@.*\n((?: {8,}.*\n)*)", CI)
    assert steps
    for step in steps:
        assert re.search(r"terraform_version: \d+\.\d+\.\d+\b", step), step


def test_every_folder_ci_initialises_has_a_committed_lock_file():
    folders = {str(Path(f).parent) for f in tracked("infra/*.tf")}
    locked = {str(Path(f).parent) for f in tracked("infra/*.terraform.lock.hcl")}
    assert folders and folders - locked == set()


def test_ci_init_keeps_to_the_lock_file_and_its_failure_stops_the_step():
    inits = [ln.strip() for ln in CI.splitlines() if re.search(r"^\s*terraform .*\binit\b", ln)]
    assert inits
    for line in inits:
        assert "-lockfile=readonly" in line
        assert "&&" not in line and "||" not in line  # bash -e ignores a failure left of these
