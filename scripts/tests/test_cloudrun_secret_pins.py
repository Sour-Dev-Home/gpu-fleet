"""ADR 0126: the broker's Secret Manager references name a version, never a literal "latest".

With "latest", adding a secret version changes what the next revision reads and no plan line shows it. Each
reference takes a variable (default "latest", so a fresh clone plans as before; the live stack pins a number).
The only literal left is the "-previous" overlap, which exists only while rotation_in_progress is true.
"""

import re
from pathlib import Path

FLEET = Path(__file__).resolve().parents[2] / "infra" / "gcp" / "fleet"
CLOUDRUN = (FLEET / "cloudrun.tf").read_text(encoding="utf-8")
VARIABLES = (FLEET / "variables.tf").read_text(encoding="utf-8")
PINNED = ("worker_token_version", "admin_token_version", "grafana_token_version")


def test_only_the_rotation_overlap_may_read_latest() -> None:
    literal = [m.start() for m in re.finditer(r'version\s*=\s*"latest"', CLOUDRUN)]
    assert len(literal) == 1, (
        f"{len(literal)} literal latest references; only the -previous overlap may keep one"
    )
    assert "FLEET_ADMIN_TOKEN_PREVIOUS" in CLOUDRUN[literal[0] - 700 : literal[0]]


def test_each_pinned_secret_has_a_validated_variable_defaulting_to_latest() -> None:
    for name in PINNED:
        assert f"version = var.{name}" in CLOUDRUN, name
        block = VARIABLES[VARIABLES.index(f'variable "{name}"') :]
        block = block[: block.index("\n}\n")]
        assert 'default     = "latest"' in block, name
        assert '"^(latest|[1-9][0-9]*)$"' in block, name
