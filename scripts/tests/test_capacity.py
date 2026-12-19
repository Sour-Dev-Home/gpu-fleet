"""The capacity dashboard (ADR 0120) reads only metrics the Alloy config exports, and the process filter
matches the programs agents start (and not the maintainer's browser)."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = (ROOT / "observability" / "alloy" / "config.alloy").read_text(encoding="utf-8")
DASHBOARD = json.loads(
    (ROOT / "observability" / "grafana" / "dashboards" / "capacity.json").read_text(
        encoding="utf-8"
    )
)
FAMILIES = json.loads(
    (ROOT / "observability" / "process-families.json").read_text(encoding="utf-8")
)["families"]

KEPT_PROCESS_METRICS = {
    "windows_process_working_set_private_bytes",
    "windows_process_cpu_time_total",
}


def collectors() -> set[str]:
    block = re.search(r"enabled_collectors\s*=\s*\[([^\]]*)\]", CONFIG)
    assert block, "enabled_collectors not found"
    return set(re.findall(r'"([a-z_]+)"', block.group(1)))


def include_text() -> str:
    m = re.search(r'^\s*include\s*=\s*"(.*)"\s*$', CONFIG, flags=re.MULTILINE)
    assert m, "the process block has no include regex"
    return m.group(1).replace("\\\\", "\\")  # Alloy string -> the regex it holds


def exprs() -> list[str]:
    return [t["expr"] for p in DASHBOARD["panels"] for t in p.get("targets", []) if "expr" in t]


def test_the_process_collector_is_on_and_limited_to_the_programs_agents_start():
    assert "process" in collectors()
    rx = re.compile(include_text())
    for name in [
        "claude",
        "node",
        "python",
        "pytest",
        "uv",
        "dotnet",
        "MSBuild",
        "VBCSCompiler",
        "testhost",
        "java",
        "postgres",
        "pwsh",
        "powershell",
        "bash",
        "ollama",
        "com.docker.backend",
        "vmmem",
        "vmmemWSL",
        "python#1",
    ]:
        assert rx.search(name), f"{name} should be measured"
    for name in ["chrome", "explorer", "Code", "pythonw-evil", "nodemon", "comXdockerXbackend"]:
        assert not rx.search(name), f"{name} should not be measured"


def test_the_alloy_include_regex_and_the_shared_family_list_name_the_same_programs():
    # One list (observability/process-families.json) drives measure-step.ps1 and the charts; Alloy cannot read it,
    # so this keeps the regex in step with it.
    names = {n for f in FAMILIES.values() for n in f}
    alternation = re.search(r"\^\((.*?)\)\(#", include_text()).group(1)
    in_regex = {a.replace("\\.", ".") for a in alternation.split("|")}
    assert in_regex == names
    rx = re.compile(include_text())
    assert all(rx.search(n) for n in names)


def test_only_two_process_metric_families_are_kept():
    assert 'prometheus.relabel "pc"' in CONFIG
    kept = re.search(r'regex\s*=\s*"windows_process_\(([^)]*)\)"', CONFIG)
    assert (
        kept and {f"windows_process_{n}" for n in kept.group(1).split("|")} == KEPT_PROCESS_METRICS
    )
    scrape = CONFIG[CONFIG.index('prometheus.scrape "pc"') :]
    assert "prometheus.relabel.pc.receiver" in scrape.split("}")[0]


def test_every_dashboard_metric_is_exported_by_the_alloy_config():
    used = set().union(*(set(re.findall(r"\bwindows_[a-z_]+", e)) for e in exprs()))
    assert "windows_memory_available_bytes" in used
    for metric in used:
        collector = metric.split("_")[1]
        assert collector in collectors(), f"{metric} needs the {collector} collector"
        if collector == "process":
            assert metric in KEPT_PROCESS_METRICS, f"{metric} is dropped by the relabel step"


def test_the_reserve_and_datasource_variables_exist_and_panels_use_them():
    variables = {v["name"]: v for v in DASHBOARD["templating"]["list"]}
    assert variables["reserve_gb"]["query"] == "4"
    assert variables["datasource"]["type"] == "datasource"
    assert any("${reserve_gb}" in e for e in exprs())
    for panel in DASHBOARD["panels"]:
        assert panel["datasource"]["uid"] == "${datasource}", panel["title"]


def test_the_panels_the_portfolio_shows_are_readable():
    titles = {p["title"] for p in DASHBOARD["panels"]}
    assert {"Free memory minus reserve", "Available memory vs reserve"} <= titles
    for panel in DASHBOARD["panels"]:
        assert panel["description"], panel["title"]
        assert panel["fieldConfig"]["defaults"].get("unit"), panel["title"]
        if panel["type"] == "timeseries":
            assert panel["options"]["legend"]["displayMode"] != "hidden", panel["title"]
    stacked = next(p for p in DASHBOARD["panels"] if "sum by (process)" in p["targets"][0]["expr"])
    assert stacked["fieldConfig"]["defaults"]["custom"]["stacking"]["mode"] == "normal"
