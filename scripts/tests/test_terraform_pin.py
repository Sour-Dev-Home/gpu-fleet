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
    uses = re.findall(r"^ +- uses: hashicorp/setup-terraform@", CI, re.MULTILINE)
    pinned = re.findall(
        r"^ +- uses: hashicorp/setup-terraform@[0-9a-f]{40} .*\n"
        r" +with:\n +terraform_version: \d+\.\d+\.\d+(?: #.*)?$",
        CI,
        re.MULTILINE,
    )
    assert uses and len(pinned) == len(uses)


def test_every_folder_ci_initialises_has_a_committed_lock_file():
    folders = {str(Path(f).parent) for f in tracked("infra/*.tf")}
    locked = {str(Path(f).parent) for f in tracked("infra/*.terraform.lock.hcl")}
    assert folders and folders - locked == set()


# The whole step, word for word: a pattern would miss `init && validate` over two lines, `init | tail`, `set +e` or
# `validate || true`, and each of those lets a failed folder pass. The next step follows directly, so no other key
# (shell, continue-on-error, if) can be added to it.
STEP = """\
        run: |
          folders=$(find infra -name '*.tf' -printf '%h\\n' | sort -u)
          test -n "$folders"
          for d in $folders; do
            terraform -chdir="$d" init -backend=false -input=false -lockfile=readonly
            terraform -chdir="$d" validate
          done
      - """


def test_ci_init_keeps_to_the_lock_file_and_any_failure_stops_the_step():
    head, found, _ = CI.partition(STEP)
    assert found
    step = head[head.rindex("\n      - ") :].splitlines()[1:]
    assert step[0] == "      - name: Terraform validate (each folder with .tf files)"
    assert all(line.strip().startswith("#") for line in step[1:])
    assert len(re.findall(r"^ *terraform .*\binit\b", CI, re.MULTILINE)) == 1
