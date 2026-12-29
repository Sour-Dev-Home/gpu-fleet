"""Pass 2 by Sonnet through Claude Code (ADR 0106). No test calls Claude."""

import dataclasses
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fleet_worker.loop import JobFailed
from fleet_worker.pass2 import bundle, claude_writer, cli, config
from fleet_worker.pass2 import run as runner
from pass2_fixtures import make_chapter


@pytest.fixture(autouse=True)
def _gate_passes(
    monkeypatch,
):  # these tests run whole chapters; the guard has its own tests (ADR 0134)
    monkeypatch.setattr(
        "fleet_worker.pass2.refscore.gate", lambda data, chapter, **_: (True, "passed")
    )


CFG = config.defaults()
LINE = "Morning came late to the square."  # a script line of the fixture, 6 words


@pytest.fixture
def inp(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    return bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)


def _answer(payload):
    out = []
    for e in payload["entries"]:
        a = {"id": e["id"], "brief": "A courier waits.", "full": "A courier waits by the tower."}
        if e["type"] in ("box", "silent"):
            a["importance"] = "detail"
        out.append(a)
    return {"entries": out}


def _result(**over):
    return {"type": "result", "subtype": "success", "is_error": False, "duration_ms": 2000,
            "structured_output": {"entries": []}, "modelUsage": {"claude-sonnet-5-5": {}},
            "usage": {"input_tokens": 2, "cache_creation_input_tokens": 10, "cache_read_input_tokens": 5,
                      "output_tokens": 3}, **over}  # fmt: skip


def _fake(doc, stderr="", seen=None):
    def run(cmd, **kw):
        if seen is not None:
            seen.update(cmd=cmd, **kw)
        out = doc if isinstance(doc, str) else json.dumps(doc)
        return subprocess.CompletedProcess(cmd, 0, out, stderr)

    return run


def test_the_call_has_no_tools_no_key_and_the_answer_schema(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("FLEET_ADMIN_TOKEN", "x")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "x")
    monkeypatch.setenv("CLAUDE_CODE_USE_VERTEX", "1")
    seen = {}
    got = claude_writer.ask("pass2-v6", {"entries": []}, "a note", run=_fake(_result(), seen=seen))
    assert got == claude_writer.Reply({"entries": []}, 2.0, 20, "claude-sonnet-5-5")
    cmd = seen["cmd"]
    assert cmd[cmd.index("--tools") + 1] == "" and "--safe-mode" in cmd
    assert "entries" in json.loads(cmd[cmd.index("--json-schema") + 1])["properties"]
    assert {"--strict-mcp-config", "--no-session-persistence"} <= set(cmd)
    assert not [k for k in seen["env"] if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_USE_"))]
    assert "FLEET_ADMIN_TOKEN" not in seen["env"] and "PATH" in {k.upper() for k in seen["env"]}
    assert Path(seen["cwd"]).resolve() != Path.cwd() and not Path(seen["cwd"]).exists()
    assert seen["input"].endswith("a note") and "a note" not in " ".join(cmd)


def test_a_reply_without_an_object_is_none_so_the_repair_asks_again():
    got = claude_writer.ask("pass2-v6", {}, run=_fake(_result(structured_output=None)))
    assert got.answer is None


@pytest.mark.parametrize(
    ("doc", "stderr"),
    [
        (_result(is_error=True, result="You've hit your session limit"), ""),
        ("", "usage limit reached"),
        ("", "5-hour limit reached"),
    ],
)
def test_the_usage_limit_is_its_own_error(doc, stderr):
    with pytest.raises(claude_writer.Limit):
        claude_writer.ask("pass2-v6", {}, run=_fake(doc, stderr))


def test_any_other_failure_is_a_failed_job_without_the_reply_text():
    with pytest.raises(JobFailed) as e:
        claude_writer.ask("pass2-v6", {}, run=_fake(_result(is_error=True, result="courier"), "courier"))  # fmt: skip
    assert "courier" not in str(e.value)


def test_a_timeout_is_a_failed_job():
    def run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)

    with pytest.raises(JobFailed, match="timeout"):
        claude_writer.ask("pass2-v6", {}, run=run)


def test_game_lines_in_the_shot_notes_and_the_card_are_not_sent(inp):
    shots = [dict(s) for s in inp.bundle["shots"]]
    shots[0] = {
        **shots[0],
        "actions": [f'A subtitle reads "{LINE}"', "A courier walks."],
        "on_screen_text": ["Wait.", "INN"],  # "Wait." is a whole script line, shorter than a run
        "people": [{"position": "left", "appearance": "red scarf", "doing": f"says {LINE}"}],
    }
    b = {
        **inp.bundle,
        "shots": shots,
        "card": {"text": f"He waits. {LINE}"},
        "dialogue": [{**inp.bundle["dialogue"][0], "text": LINE}],
    }
    got = claude_writer.without_game_lines(dataclasses.replace(inp, bundle=b), 6).bundle
    assert "morning came late" not in json.dumps(got).lower()
    assert got["shots"][0]["actions"] == ["A courier walks."]
    assert got["shots"][0]["on_screen_text"] == ["INN"]
    assert got["shots"][0]["people"] == [
        {"position": "left", "appearance": "red scarf", "doing": ""}
    ]
    assert got["card"] == {"text": "He waits."}
    assert got["entries"] == inp.bundle["entries"] and got["shots"][1:] == inp.bundle["shots"][1:]


@pytest.mark.parametrize("partial", [False, True])
def test_an_offsite_repair_note_never_quotes_the_copied_line(inp, tmp_path, partial):
    sub = inp
    if partial:
        sub = dataclasses.replace(inp, skeleton=[e for e in inp.skeleton if e["type"] == "silent"])
    ids = {e["id"] for e in sub.skeleton}
    sub = dataclasses.replace(sub, bundle={**inp.bundle, "entries": [e for e in inp.bundle["entries"] if e["id"] in ids]})  # fmt: skip
    bad = _answer(sub.bundle)
    bad["entries"][0]["full"] = f"Then {LINE}"
    notes = []

    def ask(b, note):
        notes.append(note)
        return bad

    got = runner.run_scene(sub, ask, "m", "d", CFG, 15.0, tmp_path / "o.json", partial=partial, offsite=True)  # fmt: skip
    assert got.status == "failed" and len(notes) > 1 and "script-run" in notes[-1]
    assert not any("morning came late" in n.lower() for n in notes)


def _args(tmp_path, *more):
    return ["run", "--data", str(tmp_path / "data"), "--chapter", "ch1", "--table", str(tmp_path / "table"),
            *more]  # fmt: skip


def _no_local(monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("the Sonnet writer must not touch the local model")

    monkeypatch.setattr(cli, "_client", refuse)
    monkeypatch.setattr(cli, "check_models", refuse)


def test_run_writes_a_scene_too_big_for_the_local_model_in_one_call(
    tmp_path, inp, monkeypatch, capsys
):
    _no_local(monkeypatch)
    monkeypatch.setattr(bundle, "MAX_NUM_CTX", 10)
    monkeypatch.setitem(
        config.OPTIONS, runner.PROMPT, {**config.OPTIONS[runner.PROMPT], "num_ctx": 10}
    )
    calls = []

    def ask(version, payload, note=""):
        calls.append(payload)
        return claude_writer.Reply(_answer(payload), 1.0, 20, "claude-sonnet-5-5")

    monkeypatch.setattr(claude_writer, "ask", ask)
    out = tmp_path / "try"
    assert cli.main(_args(tmp_path, "--out", str(out))) == 0
    assert len(calls) == 1 and len(calls[0]["entries"]) == len(inp.skeleton)
    doc = json.loads((out / "ch1-s002" / "pass2.json").read_text("utf-8"))
    assert doc["model"] == "sonnet" and doc["model_digest"] == "claude-code/sonnet"
    log = json.loads((out / "review" / "pass2-runs.jsonl").read_text("utf-8"))
    assert log["tokens"] == 20 and log["resolved_model"] == "claude-sonnet-5-5"
    assert not (tmp_path / "data" / "ch1-s002" / "pass2.json").exists()
    assert not (tmp_path / "data" / "review").exists()
    assert "courier" not in capsys.readouterr().out
    assert cli.main(_args(tmp_path, "--out", str(out))) == 0 and len(calls) == 1  # cached


def test_run_stops_at_the_usage_limit_and_writes_nothing(tmp_path, inp, monkeypatch, capsys):
    _no_local(monkeypatch)

    def ask(*_a, **_k):
        raise claude_writer.Limit("usage limit")

    monkeypatch.setattr(claude_writer, "ask", ask)
    assert cli.main(_args(tmp_path)) == 3
    assert "usage limit" in capsys.readouterr().out
    assert not (tmp_path / "data" / "ch1-s002" / "pass2.json").exists()


def _with_shot(inp, **fields):
    shots = [{**inp.bundle["shots"][0], **fields}, *inp.bundle["shots"][1:]]
    return dataclasses.replace(inp, bundle={**inp.bundle, "shots": shots})


@pytest.mark.parametrize(
    "items",
    [
        ["Morning came late", "to the square."],
        ["Courier: Wait."],
        ["Wait. Morning came late"],
        ["clock tower"],
    ],
)
def test_a_piece_of_a_subtitle_is_not_sent(inp, items):
    got = claude_writer.without_game_lines(_with_shot(inp, on_screen_text=[*items, "INN"]), 6)
    assert got.bundle["shots"][0]["on_screen_text"] == ["INN"]


@pytest.mark.parametrize(
    "actions",
    [
        ["He says Morning came late\nto the square."],
        ["He says Morning came late", "to the square."],
    ],
)
def test_a_line_split_over_a_line_break_or_two_notes_is_not_sent(inp, actions):
    got = claude_writer.without_game_lines(_with_shot(inp, actions=[*actions, "He waits."]), 6)
    left = got.bundle["shots"][0]["actions"]
    assert left[-1] == "He waits."
    assert "morning came late to the square" not in " ".join(" ".join(left).split()).lower()


def test_a_script_line_in_the_bible_is_not_sent(inp):
    b = [{**inp.bundle["bible"][0], "full": f"A courier. {LINE}"}]
    got = claude_writer.without_game_lines(dataclasses.replace(inp, bundle={**inp.bundle, "bible": b}), 6)  # fmt: skip
    assert got.bundle["bible"][0]["full"] == "A courier."


def test_the_logged_model_is_the_sonnet_one():
    doc = _result(modelUsage={"claude-haiku-5-5": {}, "claude-sonnet-5-5": {}})
    assert claude_writer.ask("pass2-v6", {}, run=_fake(doc)).model == "claude-sonnet-5-5"


def test_run_filters_the_scene_before_it_is_sent(tmp_path, inp, monkeypatch):
    _no_local(monkeypatch)
    note = tmp_path / "data" / "ch1-s002" / "pass1" / "001-1.json"
    doc = json.loads(note.read_text("utf-8"))
    doc["observation"]["actions"] = [f"A subtitle reads {LINE}", "A courier walks."]
    note.write_text(json.dumps(doc), encoding="utf-8")
    sent = []

    def ask(version, payload, note=""):
        sent.append(json.dumps(payload).lower())
        return claude_writer.Reply(_answer(payload), 1.0, 20, "claude-sonnet-5-5")

    monkeypatch.setattr(claude_writer, "ask", ask)
    assert cli.main(_args(tmp_path)) == 0
    assert "a courier walks." in sent[0] and "morning came late" not in sent[0]


def _two_scenes(tmp_path):
    data = tmp_path / "data"
    shutil.copytree(data / "ch1-s002", data / "ch1-s003")
    p = data / "ch1" / "borders.confirmed.json"
    b = json.loads(p.read_text("utf-8"))
    b["scenes"].append({**b["scenes"][0], "scene": "ch1-s003"})
    p.write_text(json.dumps(b), encoding="utf-8")


def test_a_limit_keeps_the_finished_scene_and_a_rerun_resumes(tmp_path, inp, monkeypatch):
    _no_local(monkeypatch)
    _two_scenes(tmp_path)
    calls, limited = [], [True]

    def ask(version, payload, note=""):
        calls.append(payload["scene"])
        if payload["scene"] == "ch1-s003" and limited[0]:
            raise claude_writer.Limit("usage limit")
        return claude_writer.Reply(_answer(payload), 1.0, 20, "claude-sonnet-5-5")

    monkeypatch.setattr(claude_writer, "ask", ask)
    done = tmp_path / "data" / "ch1-s002" / "pass2.json"
    assert cli.main(_args(tmp_path)) == 3 and done.exists()
    log = (tmp_path / "data" / "review" / "pass2-runs.jsonl").read_text("utf-8").splitlines()
    assert [json.loads(x)["status"] for x in log] == ["written", "stopped"]
    limited[0] = False
    assert cli.main(_args(tmp_path)) == 0
    assert calls == ["ch1-s002", "ch1-s003", "ch1-s003"]


def test_another_failed_call_fails_only_its_scene(tmp_path, inp, monkeypatch):
    _no_local(monkeypatch)
    _two_scenes(tmp_path)

    def ask(version, payload, note=""):
        if payload["scene"] == "ch1-s002":
            raise JobFailed("timeout", "claude call timed out", True)
        return claude_writer.Reply(_answer(payload), 1.0, 20, "claude-sonnet-5-5")

    monkeypatch.setattr(claude_writer, "ask", ask)
    assert cli.main(_args(tmp_path)) == 1
    assert not (tmp_path / "data" / "ch1-s002" / "pass2.json").exists()
    assert (tmp_path / "data" / "ch1-s003" / "pass2.json").exists()


def test_a_trial_run_skips_a_scene_made_by_hand_in_the_data_folder(tmp_path, inp, monkeypatch):
    _no_local(monkeypatch)
    monkeypatch.setattr(claude_writer, "ask", lambda *_a, **_k: pytest.fail("no call"))
    (tmp_path / "data" / "ch1-s002" / "pass2.json").write_text(json.dumps({"producer": "hand", "entries": []}), encoding="utf-8")  # fmt: skip
    out = tmp_path / "try"
    assert cli.main(_args(tmp_path, "--out", str(out))) == 0
    assert not (out / "ch1-s002" / "pass2.json").exists()


def test_each_scene_is_reported_when_asked(tmp_path, inp, monkeypatch, capsys):
    _no_local(monkeypatch)
    _two_scenes(tmp_path)
    monkeypatch.setattr(
        claude_writer,
        "ask",
        lambda v, p, note="": claude_writer.Reply(_answer(p), 1.0, 20, "claude-sonnet-5-5"),
    )
    monkeypatch.setenv("FLEET_PROGRESS", "1")
    assert cli.main(_args(tmp_path)) == 0
    got = [x for x in capsys.readouterr().out.splitlines() if x.startswith("::progress ")]
    assert [
        (d["done"], d["total"], d["item"]) for d in (json.loads(x.split(" ", 1)[1]) for x in got)
    ] == [(0, 2, "ch1-s002"), (1, 2, "ch1-s003"), (2, 2, "")]
