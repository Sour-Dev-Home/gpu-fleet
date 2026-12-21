"""ADR 0139: the timeline of an agent job, read from its Claude session log. Fixtures are invented, with the real
structure: events with `timestamp`; assistant events with tool_use blocks (`id`, `name`), user events with tool_result
blocks (`tool_use_id`). Metadata only: no command text, path or secret may reach the result."""

import json
import logging

import pytest
from fleet_worker.agent import timeline

SECRET = "SECRET-MARKER-123"


def ts(sec: float) -> str:
    whole = int(sec)
    return f"2026-12-21T10:{whole // 60:02d}:{whole % 60:02d}.{round((sec - whole) * 1000):03d}Z"


def prompt(at):
    return {
        "type": "user",
        "timestamp": ts(at),
        "message": {"content": [{"type": "text", "text": f"do {SECRET}"}]},
    }


def reply(at, *calls):
    """calls: (id, name, input)"""
    blocks = [{"type": "tool_use", "id": i, "name": n, "input": inp} for i, n, inp in calls]
    return {
        "type": "assistant",
        "timestamp": ts(at),
        "message": {"content": blocks or [{"type": "text", "text": "ok"}]},
    }


def result(at, *ids):
    return {"type": "user", "timestamp": ts(at),
            "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": SECRET} for i in ids]}}  # fmt: skip


def bash(cmd):
    return {"command": cmd, "description": SECRET}


def log_of(tmp_path, events, extra_lines=()):
    p = tmp_path / "s.jsonl"
    p.write_text(
        "\n".join([*(json.dumps(e) for e in events), *extra_lines]) + "\n", encoding="utf-8"
    )
    return p


def test_sequential_calls_split_model_and_tool_time(tmp_path):
    p = log_of(tmp_path, [
        prompt(0), reply(4, ("a", "Bash", bash("dotnet build x"))), result(34, "a"),
        reply(36, ("b", "Read", {"file_path": "C:/x"})), result(37, "b"), reply(40),
    ])  # fmt: skip
    t = timeline.read_timeline(p)
    assert t["model_seconds"] == 4 + 2 + 3
    assert t["tool_seconds"] == 31.0
    assert t["by_kind"] == {
        "build": {"calls": 1, "seconds": 30.0},
        "Read": {"calls": 1, "seconds": 1.0},
    }
    assert list(t["by_kind"]) == ["build", "Read"]  # biggest first
    assert t["slowest"] == [{"kind": "build", "seconds": 30.0}, {"kind": "Read", "seconds": 1.0}]


def test_parallel_calls_count_once_in_the_wall_clock_split_but_each_in_its_kind(tmp_path):
    p = log_of(tmp_path, [
        prompt(0), reply(1, ("a", "Bash", bash("pytest -q")), ("b", "Bash", bash("dotnet test"))),
        result(11, "a"), result(21, "b"), reply(22),
    ])  # fmt: skip
    t = timeline.read_timeline(p)
    assert t["tool_seconds"] == 20.0  # union of [1,11] and [1,21]
    assert t["by_kind"] == {"test": {"calls": 2, "seconds": 30.0}}  # per-call sums
    assert t["model_seconds"] == 1 + 1


def test_a_call_with_no_result_is_left_out(tmp_path):
    p = log_of(tmp_path, [prompt(0), reply(1, ("a", "Edit", {})), result(3, "a"), reply(4, ("b", "Bash", bash("git status")))])  # fmt: skip
    t = timeline.read_timeline(p)
    assert t["by_kind"] == {"Edit": {"calls": 1, "seconds": 2.0}}


def test_bad_lines_are_skipped(tmp_path):
    p = log_of(tmp_path, [prompt(0), reply(2, ("a", "Read", {})), result(5, "a")],
               extra_lines=["{not json", "[1,2]", '{"type":"assistant","timestamp":"yesterday"}', ""])  # fmt: skip
    t = timeline.read_timeline(p)
    assert (t["model_seconds"], t["tool_seconds"]) == (2.0, 3.0)


def test_an_empty_or_foreign_file_is_an_error_for_the_caller_to_turn_into_null(tmp_path):
    for body in ("", '{"type":"mode"}\n', "garbage\n"):
        p = tmp_path / "e.jsonl"
        p.write_text(body, encoding="utf-8")
        with pytest.raises(ValueError):
            timeline.read_timeline(p)


def test_only_the_ten_slowest_calls_are_listed(tmp_path):
    events, at = [prompt(0)], 1.0
    for i in range(12):
        events += [reply(at, (f"c{i}", "Read", {})), result(at + i + 1, f"c{i}")]
        at += i + 2
    t = timeline.read_timeline(log_of(tmp_path, events))
    assert [s["seconds"] for s in t["slowest"]] == [float(n) for n in range(12, 2, -1)]
    assert t["by_kind"]["Read"]["calls"] == 12


@pytest.mark.parametrize(
    "command, kind",
    [
        ("dotnet build Mod.csproj -c Release", "build"), ("msbuild x.sln", "build"),
        ("dotnet test", "test"), ("pytest -q worker", "test"), ("npm test", "test"), ("npm run test", "test"),
        ("npx vitest run", "test"), ("bash scripts/check.sh", "check"), ("scripts/check-full.sh", "check"),
        ("./check.sh", "check"), ("scripts/heavy dotnet build", "gate"), ("git status", "git"),
        ("git -C x log", "git"), ("gh pr view 3", "gh"), ("cd x && git push", "git"),
        ("scripts/check.sh && git push", "check"), ("git add . && dotnet build", "build"),
        ("dotnet build && dotnet test", "build"), ("gh pr create && git push", "gh"),
        ("ls -la", "other"), ("echo github", "other"), ("git", "other"), ("", "other"),
    ],
)  # fmt: skip
def test_bash_kinds(command, kind):
    assert timeline.bash_kind(command) == kind


def test_other_tools_use_their_sanitized_name_and_a_bad_bash_input_is_other():
    assert timeline.tool_kind("Read", {}) == "Read"
    assert timeline.tool_kind("mcp__fleet__tool", {}) == "mcp__fleet__tool"
    assert timeline.tool_kind("Ed it/../x\n", {}) == "Edit..x"
    assert timeline.tool_kind("///", {}) == "unknown"
    assert timeline.tool_kind("Bash", None) == "other"
    assert timeline.tool_kind("Bash", {"command": 5}) == "other"


def test_the_serialized_timeline_holds_only_kind_names_and_known_keys(tmp_path):
    cmds = [f"git push https://user:{SECRET}@host/D:/work/repo", f"curl -H 'X: {SECRET}' http://h/etc/passwd",
            f"scripts/check.sh ./work/{SECRET}", f"echo {SECRET} > ../x/.env"]  # fmt: skip
    events, at = [prompt(0)], 1.0
    for i, c in enumerate(cmds):
        events += [reply(at, (f"b{i}", "Bash", bash(c)), (f"r{i}", "Read", {"file_path": f"D:/work/{SECRET}"})),
                   result(at + 5, f"b{i}", f"r{i}")]  # fmt: skip
        at += 6
    (tmp_path / "cfg" / "projects" / "enc").mkdir(parents=True)
    log_of(tmp_path / "cfg" / "projects" / "enc", events).rename(
        tmp_path / "cfg" / "projects" / "enc" / "sess.jsonl"
    )
    doc = timeline.build_timeline(
        tmp_path / "cfg", "sess", {"to_first_claude_seconds": 2, "checks_seconds": 3.5}, "j"
    )
    assert set(doc) == timeline.TIMELINE_KEYS
    assert set(doc["overhead"]) == timeline.OVERHEAD_KEYS

    def strings(x):
        if isinstance(x, str):
            yield x
        elif isinstance(x, dict):
            for k, v in x.items():
                yield k
                yield from strings(v)
        elif isinstance(x, list):
            for v in x:
                yield from strings(v)

    kinds = {"check", "gate", "build", "test", "git", "gh", "other", "Read"}
    names = set(timeline.TIMELINE_KEYS | timeline.OVERHEAD_KEYS | {"calls", "seconds", "kind"})
    odd = [s for s in strings(doc) if s not in kinds | names]
    assert odd == []
    wire = json.dumps(doc)
    assert SECRET not in wire and "work" not in wire and "/" not in wire and "\\" not in wire


def test_a_missing_log_gives_null_and_one_warning(tmp_path, caplog):
    with caplog.at_level(logging.WARNING):
        got = timeline.build_timeline(
            tmp_path / "cfg", "nope", {"to_first_claude_seconds": 0, "checks_seconds": 0}, "j1"
        )
    assert got is None
    assert [r.getMessage() for r in caplog.records] == [
        "agent timeline skipped (FileNotFoundError)"
    ]


def test_an_unexpected_shape_gives_null_and_one_warning(tmp_path, caplog):
    d = tmp_path / "cfg" / "projects" / "enc"
    d.mkdir(parents=True)
    (d / "sess.jsonl").write_text('{"type":"mode"}\n', encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        got = timeline.build_timeline(
            tmp_path / "cfg", "sess", {"to_first_claude_seconds": 0, "checks_seconds": 0}, "j1"
        )
    assert got is None and len(caplog.records) == 1
    assert SECRET not in caplog.text
