import json

import pytest
from fleet_worker.pass2 import bundle, cli, config, llm
from fleet_worker.pass2 import run as runner
from pass2_fixtures import make_chapter

CFG = config.defaults()


def _answer(payload):
    out = []
    for e in payload["entries"]:
        a = {"id": e["id"], "brief": "A courier waits.", "full": "A courier waits by the tower."}
        if e["type"] in ("box", "silent"):
            a["importance"] = "detail"
        out.append(a)
    return {"entries": out}


@pytest.fixture
def run_env(tmp_path, monkeypatch):
    make_chapter(tmp_path / "data", tmp_path / "table")
    asked = []

    def ask(_client, _model, version, payload, *, note="", num_ctx=None, **_k):
        asked.append((version, num_ctx))
        return llm.Reply(json.dumps(_answer(payload)), 0.0, 1, "stop")

    monkeypatch.setattr(cli, "_client", lambda *_a, **_k: None)
    monkeypatch.setattr(cli, "check_models", lambda _c, lock: {n: "d" * 64 for n in lock})
    monkeypatch.setattr(cli.llm, "ask", ask)
    return asked


def _args_without_scene(tmp_path):
    return ["run", "--writer", "local", "--data", str(tmp_path / "data"), "--chapter", "ch1",
            "--table", str(tmp_path / "table")]  # fmt: skip


def _args(tmp_path):
    return [*_args_without_scene(tmp_path), "--scene", "ch1-s002"]


def _inp(tmp_path):
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    return bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)


def _last_log(tmp_path):
    lines = (tmp_path / "data" / "review" / "pass2-runs.jsonl").read_text("utf-8").splitlines()
    return json.loads(lines[-1])


def test_a_scene_too_big_for_one_call_runs_as_windows_and_logs_it(
    tmp_path, run_env, monkeypatch, capsys
):
    inp = _inp(tmp_path)
    tokens = bundle.estimate(runner.PROMPT, inp.bundle)[1]
    small = tokens - 50 + config.OPTIONS[runner.PROMPT]["num_predict"]  # one call no longer fits
    monkeypatch.setattr(bundle, "MAX_NUM_CTX", small)
    monkeypatch.setattr(config, "MAX_NUM_CTX", small)
    monkeypatch.setitem(
        config.OPTIONS, runner.PROMPT, {**config.OPTIONS[runner.PROMPT], "num_ctx": small}
    )
    base = bundle.estimate(config.WINDOW_PROMPT, {**inp.bundle, "shots": [], "entries": []})[1]
    monkeypatch.setattr(config, "WINDOW_BUDGET", base + 150)

    assert cli.main(_args(tmp_path)) == 0

    doc = json.loads((tmp_path / "data" / "ch1-s002" / "pass2.json").read_text("utf-8"))
    assert doc["windows"] >= 2 and doc["prompt_version"] == "pass2-v8w"
    assert {v for v, _ in run_env} == {"pass2-v8w"}
    log = _last_log(tmp_path)
    assert log["windows"] >= 2 and log["failed_call"] is None
    assert log["prompt_version"] == "pass2-v8w"
    out = capsys.readouterr().out
    assert "ch1-s002: written" in out and "courier" not in out


def test_a_scene_that_fits_still_runs_as_one_call_with_pass2_v7(tmp_path, run_env):
    assert cli.main(_args(tmp_path)) == 0
    doc = json.loads((tmp_path / "data" / "ch1-s002" / "pass2.json").read_text("utf-8"))
    assert doc["prompt_version"] == "pass2-v8" and "windows" not in doc
    assert {v for v, _ in run_env} == {"pass2-v8"}
    log = _last_log(tmp_path)
    assert log["windows"] is None and log["failed_call"] is None
    assert log["prompt_version"] == "pass2-v8"


def test_a_hand_made_pass2_is_skipped_and_logged_as_hand(tmp_path, run_env, capsys):
    path = tmp_path / "data" / "ch1-s002" / "pass2.json"
    raw = json.dumps({"schema": "pass2-v2", "producer": "hand", "entries": []}).encode()
    path.write_bytes(raw)
    assert cli.main(_args(tmp_path)) == 0
    assert run_env == [] and path.read_bytes() == raw
    log = _last_log(tmp_path)
    assert (log["scene"], log["status"], log["first_codes"]) == ("ch1-s002", "hand", [])
    assert "ch1-s002: hand made by hand" in capsys.readouterr().out


def _hand_made_in_data(tmp_path):
    path = tmp_path / "data" / "ch1-s002" / "pass2.json"
    raw = json.dumps({"schema": "pass2-v2", "producer": "hand", "entries": []}).encode()
    path.write_bytes(raw)
    return path, raw


def test_a_named_scene_run_to_out_drafts_a_scene_hand_made_in_data(tmp_path, run_env):
    path, raw = _hand_made_in_data(tmp_path)
    out = tmp_path / "trial"
    assert cli.main([*_args(tmp_path), "--out", str(out)]) == 0
    draft = json.loads((out / "ch1-s002" / "pass2.json").read_text("utf-8"))
    assert run_env != [] and draft.get("producer") != "hand" and draft["entries"]
    assert path.read_bytes() == raw  # ADR 0134 amends ADR 0100 here; --data is never touched


def test_an_out_run_without_scene_still_skips_a_scene_hand_made_in_data(
    tmp_path, run_env, monkeypatch
):
    path, raw = _hand_made_in_data(tmp_path)
    monkeypatch.setattr("fleet_worker.pass2.refscore.gate", lambda data, chapter, **_: (True, "ok"))
    out = tmp_path / "trial"
    args = [*_args_without_scene(tmp_path), "--out", str(out)]
    assert cli.main(args) == 0
    assert not (out / "ch1-s002" / "pass2.json").exists()
    assert path.read_bytes() == raw


def test_a_named_scene_hand_made_in_out_itself_is_kept_not_redrafted(tmp_path, run_env, capsys):
    out = tmp_path / "trial"
    (out / "ch1-s002").mkdir(parents=True)
    path = out / "ch1-s002" / "pass2.json"
    raw = json.dumps({"schema": "pass2-v2", "producer": "hand", "entries": []}).encode()
    path.write_bytes(raw)
    assert cli.main([*_args(tmp_path), "--out", str(out)]) == 0
    assert run_env == [] and path.read_bytes() == raw
    assert "ch1-s002: hand made by hand" in capsys.readouterr().out


@pytest.mark.parametrize("form", ["absolute", "relative"])
def test_out_equal_to_data_with_a_named_scene_never_overwrites_a_hand_made_scene(
    tmp_path, run_env, monkeypatch, form
):
    path, raw = _hand_made_in_data(tmp_path)
    monkeypatch.chdir(tmp_path)
    out = str(tmp_path / "data") if form == "absolute" else "data"
    assert cli.main([*_args(tmp_path), "--out", out]) == 0
    assert run_env == [] and path.read_bytes() == raw


def test_a_named_scene_run_without_out_never_overwrites_a_hand_made_scene(tmp_path, run_env):
    path, raw = _hand_made_in_data(tmp_path)
    assert cli.main(_args(tmp_path)) == 0
    assert run_env == [] and path.read_bytes() == raw


def _movie_file(path, briefs):
    entries = [{"id": "card", "type": "card", "brief": "A yard."}]
    for n, (at, after, brief) in enumerate(briefs, 1):
        entries.append(
            {
                "id": f"silent:{n}",
                "type": "silent",
                "at": at,
                "silence_after": after,
                "brief": brief,
            }
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"kind": "movie", "entries": entries}), encoding="utf-8")


def test_the_gap_report_lists_each_movie_cue_as_numbers_only(tmp_path):
    # ADR 0115: id, at, silence_after, brief length, seconds spoken at cps, slack (silence_after - spoken)
    p = tmp_path / "pass2.json"
    _movie_file(p, [(4.0, 5.0, "x" * 30), (12.5, 2.0, "y" * 45)])
    got = runner.cue_gaps(p, 15.0)
    assert got == [
        {
            "id": "silent:1",
            "at": 4.0,
            "silence_after": 5.0,
            "chars": 30,
            "spoken_s": 2.0,
            "slack_s": 3.0,
        },
        {
            "id": "silent:2",
            "at": 12.5,
            "silence_after": 2.0,
            "chars": 45,
            "spoken_s": 3.0,
            "slack_s": -1.0,
        },
    ]
    assert "x" not in json.dumps(got).replace("silent", "")  # never the text


def test_the_run_log_carries_the_gap_report_of_a_hand_made_movie_scene(tmp_path, run_env):
    path = tmp_path / "data" / "ch1-s002" / "pass2.json"
    _movie_file(path, [(4.0, 5.0, "x" * 30)])
    doc = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**doc, "producer": "hand"}), encoding="utf-8")
    assert cli.main(_args(tmp_path)) == 0
    log = _last_log(tmp_path)
    assert log["status"] == "hand" and run_env == []
    assert log["cue_gaps"] == [
        {
            "id": "silent:1",
            "at": 4.0,
            "silence_after": 5.0,
            "chars": 30,
            "spoken_s": 2.0,
            "slack_s": 3.0,
        }
    ]


def test_a_cue_written_before_adr_0115_reports_no_silence(tmp_path):
    p = tmp_path / "pass2.json"
    entries = [{"id": "silent:1", "type": "silent", "at": 4.0, "room": 5.0, "brief": "x" * 30}]
    p.write_text(json.dumps({"kind": "movie", "entries": entries}), encoding="utf-8")
    (got,) = runner.cue_gaps(p, 15.0)
    assert got["silence_after"] is None and got["slack_s"] is None and got["chars"] == 30


def test_an_in_engine_scene_or_a_missing_file_has_no_gap_report(tmp_path):
    assert runner.cue_gaps(tmp_path / "none.json", 15.0) is None
    p = tmp_path / "pass2.json"
    p.write_text(json.dumps({"kind": "evt", "entries": []}), encoding="utf-8")
    assert runner.cue_gaps(p, 15.0) is None


def test_the_run_log_carries_the_gap_report_of_a_movie_scene(tmp_path, run_env, monkeypatch):
    path = tmp_path / "data" / "ch1-s002" / "pass2.json"

    def fake(inp, *_a, **_k):
        _movie_file(path, [(4.0, 5.0, "x" * 30)])
        return runner.Outcome("ch1-s002", "written", "", [])

    monkeypatch.setattr(runner, "run_scene", fake)
    assert cli.main(_args(tmp_path)) == 0
    assert _last_log(tmp_path)["cue_gaps"] == [
        {
            "id": "silent:1",
            "at": 4.0,
            "silence_after": 5.0,
            "chars": 30,
            "spoken_s": 2.0,
            "slack_s": 3.0,
        }
    ]


def test_the_run_log_of_an_in_engine_scene_has_no_gap_report(tmp_path, run_env):
    assert cli.main(_args(tmp_path)) == 0
    assert _last_log(tmp_path)["cue_gaps"] is None
