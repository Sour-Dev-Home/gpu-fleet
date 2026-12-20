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

KEPT_PROCESS_METRICS = {"windows_process_working_set_private_bytes"}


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


def relabel_rules() -> list[dict]:
    """The rules of prometheus.relabel "pc", parsed from config.alloy (defaults as in Prometheus relabelling)."""
    block = CONFIG[CONFIG.index('prometheus.relabel "pc"') :]
    block = block[: block.index('prometheus.scrape "pc"')]
    rules = []
    for body in re.findall(r"rule\s*\{(.*?)\}", block, flags=re.DOTALL):
        attrs = dict(re.findall(r'(\w+)\s*=\s*(\[[^\]]*\]|"[^"]*")', body))
        rules.append(
            {
                "source": re.findall(r'"([^"]*)"', attrs["source_labels"]),
                "regex": attrs["regex"].strip('"'),
                "target": attrs.get("target_label", '""').strip('"'),
                "replacement": attrs.get("replacement", '"$1"').strip('"'),
                "action": attrs.get("action", '"replace"').strip('"'),
            }
        )
    return rules


def apply_relabel(labels: dict) -> dict | None:
    """Prometheus relabel semantics for replace and drop/keep: anchored regex, ';' joined sources, an empty
    replacement removes the target label. Returns None when the series is dropped."""
    labels = dict(labels)
    for r in relabel_rules():
        value = ";".join(labels.get(k, "") for k in r["source"])
        m = re.fullmatch(r["regex"], value)
        if r["action"] == "drop":
            if m:
                return None
        elif r["action"] == "keep":
            if not m:
                return None
        elif r["action"] == "replace":
            if m:
                out = m.expand(r["replacement"].replace("$1", "\\1"))
                if out:
                    labels[r["target"]] = out
                else:
                    labels.pop(r["target"], None)
        else:
            raise AssertionError(f"unmodelled action {r['action']}")
    return labels


def test_the_relabel_chain_keeps_host_metrics_and_one_process_metric_and_leaves_no_scratch_label():
    assert len(relabel_rules()) == 3
    host = ["windows_cpu_time_total", "windows_memory_available_bytes"]
    for name in host:
        out = apply_relabel({"__name__": name, "mode": "idle"})
        assert out == {"__name__": name, "mode": "idle"}, name
    for name in [
        "windows_process_info",
        "windows_process_cpu_time_total",
        "windows_process_start_time",
    ]:
        assert apply_relabel({"__name__": name, "process": "node"}) is None, name
    kept = apply_relabel(
        {"__name__": "windows_process_working_set_private_bytes", "process": "node"}
    )
    assert kept == {"__name__": "windows_process_working_set_private_bytes", "process": "node"}
    assert not any(k.startswith("__fleet") for k in kept)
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
    stacked = next(p for p in DASHBOARD["panels"] if "sum by (family)" in p["targets"][0]["expr"])
    assert stacked["fieldConfig"]["defaults"]["custom"]["stacking"]["mode"] == "normal"
    free = next(p for p in DASHBOARD["panels"] if p["title"] == "Free memory minus reserve")
    assert free["fieldConfig"]["defaults"]["unit"] == "decgbytes"  # the expression yields GB


def test_the_stacked_panel_maps_every_family_in_the_shared_list():
    # label_replace(v, "family", "<family>", "process", "<regex>"): Prometheus anchors the regex.
    expr = next(e for e in exprs() if "sum by (family)" in e)
    calls = re.findall(
        r'"family",\s*"([^"]+)",\s*"process",\s*"((?:[^"\\]|\\.)*)"\)', expr, flags=re.DOTALL
    )
    mapped = [(f, re.compile(f"^(?:{rx.removeprefix('(?i)')})$", re.IGNORECASE)) for f, rx in calls]
    assert all(
        rx.startswith("(?i)") for _, rx in calls
    )  # windows_exporter keeps the program's case
    assert {f for f, _ in mapped} == set(FAMILIES), "every family needs a mapping, and no other"
    for family, names in FAMILIES.items():
        for n in names:
            for spelled in (n, n.upper(), f"{n}#2"):  # windows_exporter keeps the case and adds #N
                hits = {f for f, rx in mapped if rx.match(spelled)}
                assert hits == {family}, f"{spelled}: {hits}"


def test_a_process_outside_every_family_is_labelled_other():
    # the outermost label_replace gives family="other" to series whose family is still empty ("^$" matches the
    # missing label), so the stacked panel keeps them instead of grouping them under a blank name
    expr = next(e for e in exprs() if "sum by (family)" in e)
    assert re.search(r'"family",\s*"other",\s*"family",\s*"\^\$"\)\)\s*$', expr), (
        "the last label_replace must set family=other where family is empty"
    )
    assert expr.startswith("sum by (family) (label_replace(")
