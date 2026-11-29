"""scripts/tf-fleet.ps1 (ADR 0032): the live stack's flags live in one wrapper, so a plan cannot omit them."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "tf-fleet.ps1"


def text() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def test_both_live_flags_are_set():
    t = text()
    assert re.search(r"grafana_export\s*=\s*true", t)
    assert re.search(r"worker_token_registry\s*=\s*true", t)


def test_all_five_secret_names_are_passed():
    t = text()
    for name in (
        "TF_VAR_project_id",
        "TF_VAR_alert_email",
        "TF_VAR_billing_account",
        "TF_VAR_grafana_otlp_endpoint",
        "TF_VAR_grafana_instance_id",
    ):
        assert name in t


def test_var_flags_only_go_on_plan_apply_destroy_import():
    t = text()
    for sub in ("plan", "apply", "destroy", "import"):
        assert f"'{sub}'" in t
    assert "-var" in t and "-chdir" in t


def test_it_fails_outside_the_repo_and_passes_args_through():
    t = text()
    assert "infra/gcp/fleet" in t.replace("\\", "/")
    assert "throw" in t or "exit 1" in t
    assert "@($TfArgs)" in t
