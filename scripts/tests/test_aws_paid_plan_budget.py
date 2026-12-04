"""Text check on the $5 paid-plan budget (ADR 0062): a second budget, limit 5 USD, alerting on actual and forecast
spend through the sensitive alert_email variable, with no address written in the code. No cloud call."""

import re
from pathlib import Path

FLEET = Path(__file__).resolve().parents[2] / "infra" / "aws" / "fleet"


def guard() -> str:
    text = re.sub(r"(?m)(^|\s)#.*$", "", (FLEET / "budget.tf").read_text(encoding="utf-8"))
    start = text.index('resource "aws_budgets_budget" "paid_plan_guard"')
    return text[start:]


def test_limit_is_five_dollars_a_month():
    g = guard()
    assert re.search(r'limit_amount\s*=\s*"5(\.0)?"', g)
    assert re.search(r'time_unit\s*=\s*"MONTHLY"', g)


def test_alerts_on_actual_and_forecast_through_the_variable():
    g = guard()
    assert re.search(r'notification_type\s*=\s*"ACTUAL"', g)
    assert re.search(r'notification_type\s*=\s*"FORECASTED"', g)
    assert g.count("[var.alert_email]") == 2
    assert "@" not in g


def test_the_email_variable_is_sensitive():
    v = (FLEET / "variables.tf").read_text(encoding="utf-8")
    assert re.search(r'variable "alert_email" \{[^}]*sensitive\s*=\s*true', v, re.DOTALL)


def test_counts_everything_but_credits_and_refunds_like_the_monthly_budget():
    # A RecordType = Usage filter would hide tax, fees, support and recurring charges.
    g = guard()
    assert "cost_filter" not in g and "Usage" not in g
    assert re.search(r'metrics\s*=\s*\["UnblendedCost"\]', g)
    assert re.search(
        r'filter_expression\s*\{\s*not\s*\{\s*dimensions\s*\{\s*key\s*=\s*"RECORD_TYPE"\s*'
        r'values\s*=\s*\["Credit",\s*"Refund"\]',
        g,
    )
