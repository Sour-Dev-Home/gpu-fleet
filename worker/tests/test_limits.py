"""The subscription's 5-hour and weekly readings, taken from Claude Code's stream and printed for fleet-review (ADR 0111).
Invented numbers; no call to Claude."""

import json
import subprocess

import pytest
import test_pass1
from fleet_worker import describe, limits
from fleet_worker.pass2 import claude_writer

shot = test_pass1.shot

# The shape Claude Code 2.1.348 prints on this machine, values invented.
EVENT = {
    "type": "rate_limit_event",
    "rate_limit_info": {
        "status": "allowed", "resetsAt": 1797448800, "rateLimitType": "five_hour",
        "overageStatus": "rejected", "isUsingOverage": False, "usageScopes": ["account-1"],
        "unifiedWindows": {
            "five_hour": {"utilization": 0.02, "resetsAt": 1797448800, "status": "allowed"},
            "seven_day": {"utilization": 0.13, "resetsAt": 1797728400, "status": "allowed"},
        },
    },
}  # fmt: skip
WANT = {
    "five_hour": {"utilization": 0.02, "resetsAt": 1797448800, "status": "allowed"},
    "seven_day": {"utilization": 0.13, "resetsAt": 1797728400, "status": "allowed"},
}


def stream(*events):
    return "\n".join(e if isinstance(e, str) else json.dumps(e) for e in events)


def event(**windows):
    return {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": windows}}


def test_the_two_windows_are_kept_and_nothing_else():
    got = limits.read(stream({"type": "system"}, EVENT, {"type": "result"}))
    assert got == WANT
    assert "account-1" not in json.dumps(got)


def test_the_last_reading_of_the_run_wins():
    later = event(five_hour={"utilization": 0.5, "resetsAt": 1797450000, "status": "allowed"})
    assert limits.read(stream(EVENT, later)) == {"five_hour": later["rate_limit_info"]["unifiedWindows"]["five_hour"]}  # fmt: skip


@pytest.mark.parametrize(
    "bad",
    [
        {"utilization": "0.5", "resetsAt": 1797448800},
        {"utilization": float("nan"), "resetsAt": 1797448800},
        {"utilization": float("inf"), "resetsAt": 1797448800},
        {"utilization": True, "resetsAt": 1797448800},
        {"utilization": -0.1, "resetsAt": 1797448800},
        {"utilization": 1.5, "resetsAt": 1797448800},
        {"utilization": 0.5},
        {"utilization": 0.5, "resetsAt": "soon"},
        {"utilization": 0.5, "resetsAt": float("nan")},
        {"utilization": 0.5, "resetsAt": -4},
        {"utilization": 0.5, "resetsAt": 1797448800, "status": 7},
        "five_hour",
        None,
    ],
)
def test_a_window_with_a_wrong_field_is_dropped_and_the_other_kept(bad):
    ok = {"utilization": 0.13, "resetsAt": 1797728400, "status": "allowed"}
    assert limits.read(stream(event(five_hour=bad, seven_day=ok))) == {"seven_day": ok}


def test_a_missing_status_is_allowed():
    got = limits.read(stream(event(five_hour={"utilization": 0.1, "resetsAt": 1797448800})))
    assert got == {"five_hour": {"utilization": 0.1, "resetsAt": 1797448800}}


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        '{"type": "rate_limit_event"}',
        '{"type": "rate_limit_event", "rate_limit_info": 4}',
        '{"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": []}}',
        '{"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"other": {"utilization": 0.1, "resetsAt": 1797448800}}}}',
        "[1, 2]",
    ],
)
def test_nothing_usable_is_none_and_never_an_error(text):
    assert limits.read(text) is None


def test_report_prints_one_line_only_when_the_parent_asks(monkeypatch, capsys):
    monkeypatch.delenv("FLEET_PROGRESS", raising=False)
    limits.report(stream(EVENT))
    assert capsys.readouterr().out == ""
    monkeypatch.setenv("FLEET_PROGRESS", "1")
    limits.report(stream(EVENT))
    out = capsys.readouterr().out
    assert out == limits.PREFIX + json.dumps(WANT) + "\n"
    limits.report("nothing here")
    assert capsys.readouterr().out == ""


def test_report_never_raises(monkeypatch):
    monkeypatch.setenv("FLEET_PROGRESS", "1")
    limits.report(None)  # type: ignore[arg-type]


RESULT = {
    "type": "result", "subtype": "success", "is_error": False, "result": "A figure runs.",
    "usage": {"input_tokens": 4, "output_tokens": 30},
}  # fmt: skip


def test_describe_reports_the_reading_of_its_call(shot, monkeypatch, capsys):
    monkeypatch.setenv("FLEET_PROGRESS", "1")

    def run(cmd, *, cwd, **kw):
        import pathlib

        names = sorted(p.name for p in pathlib.Path(cwd).iterdir())
        calls = [{"type": "tool_use", "id": n, "name": "Read", "input": {"file_path": f"/x/{n}"}} for n in names]  # fmt: skip
        reads = [{"type": "tool_result", "tool_use_id": n, "is_error": False} for n in names]
        out = stream(
            EVENT,
            {"type": "assistant", "message": {"content": calls}, "parent_tool_use_id": None},
            {"type": "user", "message": {"content": reads}, "parent_tool_use_id": None},
            RESULT,
        )
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    describe.describe_piece(shot, "ab" * 32, run=run)
    assert limits.PREFIX + json.dumps(WANT) in capsys.readouterr().out.splitlines()


def test_pass2_asks_in_stream_form_and_reports_the_reading(monkeypatch, capsys):
    monkeypatch.setenv("FLEET_PROGRESS", "1")
    seen = {}
    answer = {"entries": []}
    done = dict(RESULT, structured_output=answer, duration_ms=2000, modelUsage={"claude-sonnet-5-5": {}})  # fmt: skip

    def run(cmd, **kw):
        seen["cmd"] = cmd
        out = stream({"type": "system", "subtype": "init"}, EVENT, done)
        return subprocess.CompletedProcess(cmd, 0, out, "")

    got = claude_writer.ask("pass2-v6", {"entries": []}, run=run)
    cmd = seen["cmd"]
    assert cmd[cmd.index("--output-format") + 1] == "stream-json" and "--verbose" in cmd
    assert got.answer == answer and got.tokens == 34
    assert limits.PREFIX + json.dumps(WANT) in capsys.readouterr().out.splitlines()


def test_pass2_error_and_limit_handling_hold_in_stream_form():
    def run_with(*events, stderr=""):
        return lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stream(*events), stderr)

    hit = dict(RESULT, is_error=True, result="You've hit your session limit")
    with pytest.raises(claude_writer.Limit):
        claude_writer.ask("pass2-v6", {}, run=run_with(EVENT, hit))
    with pytest.raises(claude_writer.JobFailed):
        claude_writer.ask("pass2-v6", {}, run=run_with(EVENT, dict(RESULT, is_error=True)))
    with pytest.raises(claude_writer.JobFailed):  # no result event at all
        claude_writer.ask("pass2-v6", {}, run=run_with(EVENT))


def test_pass2_reads_the_last_result_and_text_with_unicode_line_breaks():
    first = dict(RESULT, structured_output={"entries": ["old"]})
    last = dict(RESULT, structured_output={"entries": ["a\u2028b\u2029c\u0085d"]})
    out = "\n".join(json.dumps(e, ensure_ascii=False) for e in (first, EVENT, last))
    got = claude_writer.ask(
        "pass2-v6", {}, run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, out, "")
    )
    assert got.answer == last["structured_output"]


def test_an_endless_number_is_no_reading():
    text = json.dumps(event(five_hour={"utilization": 0.4, "resetsAt": 10**400}))
    assert limits.read(text) is None
