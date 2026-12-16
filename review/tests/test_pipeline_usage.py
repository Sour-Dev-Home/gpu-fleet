"""Claude usage on the Pipeline page (ADR 0111): what a step spent, from the files, and the subscription's windows, from
the running command's `::limits` line. Invented numbers; nothing calls Claude."""

import json

import pytest
from fleet_review import pipeline, pipeline_state
from fleet_review.pipeline_state import Fact
from test_pipeline import SCENE, Spawn, facts_at, hook, make, row

FIVE = {"utilization": 0.34, "resetsAt": 5_000, "status": "allowed"}
WEEK = {"utilization": 0.18, "resetsAt": 90_000, "status": "allowed"}
NOW = 1_000.0


def limits(**windows):
    return pipeline.LIMITS_HOOK + json.dumps(windows)


def usage(i=0, c=0, r=0, o=0):
    return {
        "input_tokens": i,
        "cache_creation_input_tokens": c,
        "cache_read_input_tokens": r,
        "output_tokens": o,
    }


def piece(data, scene, name, doc):
    d = data / scene / "describe"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(doc), encoding="utf-8")


def runs(data, *rows):
    p = data / "review" / "pass2-runs.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        "\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )


def run_row(scene, tokens, model="sonnet", chapter="ch1", **more):
    return {
        "chapter": chapter,
        "scene": scene,
        "model": model,
        "status": "written",
        "tokens": tokens,
        **more,
    }


# ---- tokens, from the files ----
def test_describe_tokens_add_the_four_counts_of_every_piece(tmp_path):
    piece(tmp_path, "ch1-s001", "001-1.json", {"usage": usage(2, 10, 5, 3)})
    piece(tmp_path, "ch1-s001", "002-1.json", {"usage": usage(100, 0, 0, 900)})
    piece(tmp_path, "ch1-s002", "001-1.json", {"usage": usage(1, 1, 1, 1)})
    assert pipeline_state.describe_tokens(tmp_path, ["ch1-s001", "ch1-s002"]) == 1024
    assert (
        pipeline_state.describe_tokens(tmp_path, ["ch1-s001"]) == 1020
    )  # another chapter's scene is not ours


def test_a_piece_with_no_usable_usage_adds_nothing_and_none_known_is_none_not_zero(tmp_path):
    assert pipeline_state.describe_tokens(tmp_path, ["ch1-s001"]) is None  # no folder
    piece(tmp_path, "ch1-s001", "001-1.json", {"text": "old result, no usage"})
    piece(tmp_path, "ch1-s001", "002-1.json", {"usage": {}})
    piece(tmp_path, "ch1-s001", "003-1.json", {"usage": usage(0, 0, 0, 0)})
    piece(tmp_path, "ch1-s001", "004-1.json", {"usage": "lots"})
    assert pipeline_state.describe_tokens(tmp_path, ["ch1-s001"]) is None
    piece(tmp_path, "ch1-s001", "005-1.json", {"usage": {"input_tokens": True, "output_tokens": -5, "cache_read_input_tokens": "9", "cache_creation_input_tokens": 7}})  # fmt: skip
    assert (
        pipeline_state.describe_tokens(tmp_path, ["ch1-s001"]) == 7
    )  # only whole, non-negative numbers


def test_pass2_tokens_count_every_run_because_a_rerun_spends_again(tmp_path):
    runs(tmp_path, run_row("ch1-s001", 1000), run_row("ch1-s001", 500), run_row("ch1-s002", 200))
    assert pipeline_state.pass2_tokens(tmp_path, "ch1") == 1700


def test_pass2_tokens_are_the_claude_rows_of_this_chapter_only(tmp_path):
    runs(
        tmp_path,
        run_row("ch1-s001", 300),
        run_row("ch1-s002", None),  # a cache hit or a skipped scene made no call
        run_row("ch1-s003", 9999, model="qwen3-vl:8b"),  # a local model's row
        run_row("ch1-s004", 9999, chapter="ch2"),
        run_row("ch1-s005", True),
        run_row("ch1-s006", "12"),
        "not json",
        "[1]",
    )
    assert pipeline_state.pass2_tokens(tmp_path, "ch1") == 300


def test_pass2_tokens_none_without_a_log_or_a_claude_row(tmp_path):
    assert pipeline_state.pass2_tokens(tmp_path, "ch1") is None
    runs(tmp_path, run_row("ch1-s001", None))
    assert pipeline_state.pass2_tokens(tmp_path, "ch1") is None


def test_a_snapshot_carries_tokens_for_the_two_claude_steps_only(tmp_path):
    piece(tmp_path, "ch1-s001", "001-1.json", {"usage": usage(o=940)})
    runs(tmp_path, run_row("ch1-s001", 12_000))
    r, _ = make(tmp_path, facts_at("pass2", describe=Fact(1, 1, SCENE), pass2=Fact(0, 2, SCENE)))
    got = {s["key"]: s["tokens"] for s in r.snapshot("ch1")["steps"]}
    assert got["describe"] == 940 and got["pass2"] == 12_000
    assert {k for k, v in got.items() if v is not None} == {"describe", "pass2"}


# ---- limits, from the running command ----
def running(tmp_path, step, lines, wall=NOW, facts=None):
    kind = {"describe": "fleet-describe", "pass2": "fleet-pass2"}.get(step, "export")
    spawn = Spawn(lines={kind: lines}, hold=kind)
    facts = facts or facts_at(
        step, **({"describe": Fact(0, 5, SCENE)} if step == "describe" else {})
    )
    r, _ = make(tmp_path, facts, spawn, wall=lambda: wall)
    r.start("ch1", step)
    assert spawn.reached.wait(5)
    return r, spawn


def finish(r, spawn):
    spawn.gate.set()
    r.join()


def test_a_running_step_shows_both_windows_from_its_command(tmp_path):
    r, spawn = running(
        tmp_path,
        "describe",
        [hook("describe", 1, 3, "001-1"), limits(five_hour=FIVE, seven_day=WEEK)],
    )
    got = row(r, "describe")["limits"]
    finish(r, spawn)
    assert got == [
        {"key": "five_hour", "percent": 34, "resets_at": 5_000, "near": False},
        {"key": "seven_day", "percent": 18, "resets_at": 90_000, "near": False},
    ]


def test_there_are_no_limits_before_a_reading_and_none_when_the_step_has_ended(tmp_path):
    r, spawn = running(tmp_path, "describe", [])
    assert row(r, "describe")["limits"] is None
    spawn.lines["fleet-describe"] = []
    finish(r, spawn)
    r, spawn = running(tmp_path, "describe", [limits(five_hour=FIVE)])
    assert row(r, "describe")["limits"] is not None
    finish(r, spawn)
    assert (
        row(r, "describe")["limits"] is None
    )  # the reading was of the run; it is no news after it


def test_another_step_never_shows_limits(tmp_path):
    r, spawn = running(tmp_path, "describe", [limits(five_hour=FIVE)])
    other = next(s for s in r.snapshot("ch1")["steps"] if s["key"] == "export")
    done = {s["key"]: s["limits"] for s in r.snapshot("ch1")["steps"]}
    finish(r, spawn)
    assert other["limits"] is None and [k for k, v in done.items() if v] == ["describe"]


@pytest.mark.parametrize(
    ("window", "near"),
    [
        ({"utilization": 0.79, "resetsAt": 5_000, "status": "allowed"}, False),
        ({"utilization": 0.80, "resetsAt": 5_000, "status": "allowed"}, True),
        ({"utilization": 0.796, "resetsAt": 5_000, "status": "allowed"}, True),  # drawn as 80%
        ({"utilization": 0.30, "resetsAt": 5_000, "status": "allowed_warning"}, True),
        ({"utilization": 0.30, "resetsAt": 5_000, "status": "rejected"}, True),
        ({"utilization": 0.30, "resetsAt": 5_000}, False),
    ],
)
def test_a_window_is_near_the_limit_at_a_warning_a_rejection_or_80_percent(tmp_path, window, near):
    r, spawn = running(tmp_path, "pass2", [limits(five_hour=window)])
    got = row(r, "pass2")["limits"]
    finish(r, spawn)
    assert [w["near"] for w in got] == [near]


def test_a_window_whose_reset_has_passed_is_hidden(tmp_path):
    r, spawn = running(
        tmp_path, "describe", [limits(five_hour=dict(FIVE, resetsAt=NOW - 1), seven_day=WEEK)]
    )
    got = row(r, "describe")["limits"]
    finish(r, spawn)
    assert [w["key"] for w in got] == ["seven_day"]
    r, spawn = running(tmp_path, "describe", [limits(five_hour=dict(FIVE, resetsAt=NOW - 1))])
    assert row(r, "describe")["limits"] is None  # none left: no row at all
    finish(r, spawn)


@pytest.mark.parametrize(
    "line",
    [
        pipeline.LIMITS_HOOK + "{not json",
        pipeline.LIMITS_HOOK + "[1]",
        pipeline.LIMITS_HOOK + '{"five_hour": 3}',
        pipeline.LIMITS_HOOK + '{"five_hour": {"utilization": "0.5", "resetsAt": 5000}}',
        pipeline.LIMITS_HOOK + '{"five_hour": {"utilization": NaN, "resetsAt": 5000}}',
        pipeline.LIMITS_HOOK + '{"five_hour": {"utilization": 1.4, "resetsAt": 5000}}',
        pipeline.LIMITS_HOOK + '{"five_hour": {"utilization": 0.4, "resetsAt": true}}',
        pipeline.LIMITS_HOOK + '{"five_hour": {"utilization": 0.4, "resetsAt": 5000000}}',  # ms
        pipeline.LIMITS_HOOK + '{"five_hour": {"utilization": 0.4, "resetsAt": 1e300}}',
        pipeline.LIMITS_HOOK + '{"five_hour": {"utilization": 0.4, "resetsAt": ' + "9" * 401 + "}}",
        pipeline.LIMITS_HOOK + '{"month": {"utilization": 0.4, "resetsAt": 5000}}',
    ],
)
def test_an_untrusted_line_gives_no_ring_and_does_not_fail_the_run(tmp_path, line):
    r, spawn = running(tmp_path, "describe", [line])
    assert row(r, "describe")["limits"] is None
    finish(r, spawn)
    assert row(r, "describe")["status"] != "failed"


def test_only_the_two_windows_and_three_fields_get_through(tmp_path):
    wide = dict(FIVE, account="acct-123", usageScopes=["x"])
    r, spawn = running(tmp_path, "describe", [limits(five_hour=wide, usageScopes=["acct-123"])])
    shown = json.dumps(r.snapshot("ch1"))
    finish(r, spawn)
    assert "acct-123" not in shown and "usageScopes" not in shown


def test_a_limits_line_is_not_a_log_line_and_not_a_reason_for_failure(tmp_path):
    spawn = Spawn(lines={"fleet-pass2": [limits(five_hour=FIVE)]}, rc={"fleet-pass2": 1})
    r, _ = make(tmp_path, facts_at("pass2"), spawn)
    r.start("ch1", "pass2")
    r.join()
    got = row(r, "pass2")
    assert got["status"] == "failed" and "limits" not in (got["message"] or "")
    log = (tmp_path / "review" / "runs" / "ch1.pass2.log").read_text("utf-8")
    assert "five_hour" not in log


def test_the_names_this_package_copies_are_the_worker_s():
    from fleet_review import runner as R

    worker = R.REPO / "worker" / "src" / "fleet_worker"
    assert f'PREFIX = "{pipeline.LIMITS_HOOK}"' in (worker / "limits.py").read_text("utf-8")
    assert f'MODEL = "{pipeline_state.CLAUDE_MODEL}"' in (
        worker / "pass2" / "claude_writer.py"
    ).read_text("utf-8")


def test_a_bad_line_after_a_good_reading_keeps_the_good_one(tmp_path):
    r, spawn = running(
        tmp_path, "describe", [limits(five_hour=FIVE), pipeline.LIMITS_HOOK + "{not json"]
    )
    got = row(r, "describe")["limits"]
    finish(r, spawn)
    assert [w["percent"] for w in got] == [34]


def test_a_reading_printed_by_another_steps_command_is_not_shown(tmp_path):
    spawn = Spawn(lines={"bible": [limits(five_hour=FIVE)]}, hold="bible")
    r, _ = make(tmp_path, facts_at("cast"), spawn, wall=lambda: NOW)
    r.start("ch1", "cast")
    assert spawn.reached.wait(5)
    got = row(r, "cast")
    finish(r, spawn)
    assert got["status"] == "running" and got["limits"] is None
