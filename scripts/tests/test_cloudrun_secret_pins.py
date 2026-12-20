"""ADR 0126: the broker's Secret Manager references name a version, never a literal "latest".

With "latest", adding a secret version changes what every new instance reads, at startup, and no plan line shows it. Each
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
    anchor = CLOUDRUN.index("for_each = var.rotation_in_progress")
    block_end = CLOUDRUN.index("\n      }\n", anchor)  # closing brace of the dynamic "env" block
    assert anchor < literal[0] < block_end, (
        "the literal latest is outside the rotation overlap block"
    )
    assert "FLEET_ADMIN_TOKEN_PREVIOUS" in CLOUDRUN[anchor : literal[0]]


# Which secret each pin must sit on: the env block holding `version = var.<name>` has to name this marker.
PAIRINGS = {
    "admin_token_version": '"fleet-admin-token"]',
    "worker_token_version": 'FLEET_WORKER_TOKEN = "fleet-worker-token" }',
    "grafana_token_version": "grafana_token_broker",
}


def test_each_pin_sits_on_its_own_secret() -> None:
    for name, marker in PAIRINGS.items():
        uses = [m.start() for m in re.finditer(rf"version\s*=\s*var\.{name}\b", CLOUDRUN)]
        assert len(uses) == 1, name
        starts = [
            m.start()
            for m in re.finditer(r'^\s*(?:dynamic "env"|env) \{', CLOUDRUN[: uses[0]], re.MULTILINE)
        ]
        block = CLOUDRUN[starts[-1] : uses[0]]
        assert marker in block, f"var.{name} is not on the secret holding {marker}"
        for other, other_marker in PAIRINGS.items():
            if other != name:
                assert other_marker not in block, f"var.{name} sits next to {other}'s secret"


def test_each_pinned_secret_has_a_validated_variable_defaulting_to_latest() -> None:
    for name in PINNED:
        assert f"version = var.{name}" in CLOUDRUN, name
        block = VARIABLES[VARIABLES.index(f'variable "{name}"') :]
        block = block[: block.index("\n}\n")]
        assert 'default     = "latest"' in block, name
        assert '"^(latest|[1-9][0-9]*)$"' in block, name


def test_the_live_stack_pins_the_secrets_it_serves() -> None:
    # The live stack runs the worker token registry and Grafana export, so the admin and Grafana tokens are the
    # pinned secrets it serves; "latest" there would make a new version live on the next cold start (ADR 0126).
    wrapper = (FLEET.parents[2] / "scripts" / "tf-fleet.ps1").read_text(encoding="utf-8")
    live = wrapper[wrapper.index("$LiveVars = @(") :]
    live = live[: live.index("\n)")]
    entries = re.findall(
        r"^\s*'([a-z_]+)=([^']*)'", live, flags=re.MULTILINE
    )  # code lines only, not comments
    for name in ("admin_token_version", "grafana_token_version"):
        values = [v for k, v in entries if k == name]
        assert len(values) == 1, f"{name} must be set exactly once, got {values}"
        assert re.fullmatch(r"[1-9][0-9]*", values[0]), (
            f"{name} must be a version number, got {values[0]}"
        )
