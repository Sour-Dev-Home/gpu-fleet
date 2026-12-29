import hashlib
import json
import random
from pathlib import Path

import pytest
from fleet_worker.loop import JobFailed
from fleet_worker.pass2 import claude_writer, cli, judge, reference, refscore


def _doc(sid, briefs, producer="hand", kind="movie"):
    return {
        "schema": "pass2-v2",
        "scene": sid,
        "kind": kind,
        "producer": producer,
        "model": "sonnet",
        "prompt_version": "pass2-v8",
        "entries": [
            {"id": f"silent:{i + 1}", "type": "silent", "at": float(i), "brief": b, "full": b}
            for i, b in enumerate(briefs)
        ],
        "checks": {"script": []},
    }


def _setup(tmp_path, draft_briefs):
    data, drafts = tmp_path / "data", tmp_path / "drafts"
    for sid in ("ch1-s001", "ch1-s002"):
        (data / sid).mkdir(parents=True)
        (data / sid / "pass2.json").write_text(
            json.dumps(_doc(sid, ["A woman crosses the bridge.", "She drops a lantern."])),
            encoding="utf-8",
        )
    reference.freeze(data, "ch1", ["ch1-s001", "ch1-s002"], "t")
    (drafts / "ch1-s001").mkdir(parents=True)
    (drafts / "ch1-s001" / "pass2.json").write_text(
        json.dumps(_doc("ch1-s001", draft_briefs, producer=None)), encoding="utf-8"
    )
    return data, drafts


def _answer(cov, claims, concise=5, timely=5):
    return {
        "coverage": [{"ref": f"silent:{i + 1}", "verdict": v} for i, v in enumerate(cov)],
        "claims": [{"draft": f"silent:{i + 1}", "verdict": v} for i, v in enumerate(claims)],
        "concise": concise,
        "timely": timely,
    }


_REF = ["A woman crosses the bridge.", "She drops a lantern."]
_GOOD = ["A woman crosses a bridge.", "She lets a lantern fall."]


def _score(answer, draft=None):
    return refscore.scene_score(_doc("s", _REF), draft or _doc("s", _GOOD), answer, 15.0, 0.3)


def test_a_scene_meeting_every_bar_passes():
    s = _score(_answer(["covered", "covered"], ["supported", "supported"]))
    assert s["status"] == "scored" and s["coverage"] == 1.0 and s["passed"]


def test_a_partial_counts_half_and_one_false_claim_fails():
    ref, draft = (
        _doc("s", _REF),
        _doc("s", ["A woman crosses a bridge.", "A dragon lands nearby."]),
    )
    s = refscore.scene_score(
        ref, draft, _answer(["covered", "partial"], ["supported", "false"]), 15.0, 0.3
    )
    assert s["coverage"] == 0.75 and s["false"] == 1 and not s["passed"]


def test_one_false_claim_alone_fails_a_fully_covered_scene():
    s = _score(_answer(["covered", "covered"], ["supported", "false"]))
    assert s["coverage"] == 1.0 and s["false"] == 1 and not s["passed"]


def test_the_coverage_bar_is_inclusive_at_ninety_percent():
    ref = _doc("s", [f"Shot number {i} shows a door." for i in range(10)])
    draft = _doc("s", [f"Shot number {i} shows a door." for i in range(10)])
    ok = ["covered"] * 9 + ["missing"]
    a = {**_answer(ok, ["supported"] * 10)}
    assert refscore.scene_score(ref, draft, a, 15.0, 0.3)["passed"]
    a = _answer(["covered"] * 8 + ["partial", "missing"], ["supported"] * 10)
    s = refscore.scene_score(ref, draft, a, 15.0, 0.3)
    assert s["coverage"] == 0.85 and not s["passed"]


def test_a_partial_alone_weighs_half():
    s = _score(_answer(["partial", "partial"], ["supported", "supported"]))
    assert s["coverage"] == 0.5


def test_a_single_partial_passes_a_short_scene_but_a_missing_or_a_second_partial_does_not():
    # ADR 0143: in a scene of four entries one partial is 87.5%, so the 90% bar asked for a perfect score
    four = _doc("s", [f"Shot number {i} shows a door." for i in range(4)])
    score = lambda cov: refscore.scene_score(four, four, _answer(cov, ["supported"] * 4), 15.0, 0.3)
    one = score(["partial", "covered", "covered", "covered"])
    assert one["coverage"] == 0.875 and one["passed"]
    assert not score(["partial", "partial", "covered", "covered"])["passed"]
    assert not score(["missing", "covered", "covered", "covered"])["passed"]
    assert not score(["partial", "missing", "covered", "covered"])["passed"]


def test_the_concise_bar_is_three_and_the_timely_bar_four_both_inclusive():
    ok = _answer(["covered", "covered"], ["supported", "supported"], concise=3, timely=4)
    assert _score(ok)["passed"]
    low_c = _answer(["covered", "covered"], ["supported", "supported"], concise=2, timely=5)
    low_t = _answer(["covered", "covered"], ["supported", "supported"], concise=5, timely=3)
    assert not _score(low_c)["passed"] and not _score(low_t)["passed"]


def test_a_fit_problem_fails_an_otherwise_good_scene():
    frag = _doc("s", ["A woman crosses a bridge.", "bench"])
    s = _score(_answer(["covered", "covered"], ["supported", "supported"]), frag)
    assert s["fit"] == 1 and not s["passed"]


def test_a_movie_fragment_is_a_fit_problem():
    assert refscore.fit_problems(_doc("s", ["A bench."]), 15.0, 0.3) == 1


def test_an_evt_scene_without_silent_cues_skips_the_fragment_rule():
    doc = {
        "kind": "evt",
        "entries": [{"id": "box:e:1", "type": "box", "brief": "Talk.", "full": "Talk."}],
    }
    assert refscore.fit_problems(doc, 15.0, 0.3) == 0


def test_an_unscored_or_missing_scene_never_passes():
    ref = _doc("s", ["A woman crosses the bridge."])
    assert refscore.scene_score(ref, ref, None, 15.0, 0.3)["status"] == "unscored"
    m = refscore.scene_score(ref, None, None, 15.0, 0.3)
    assert m["status"] == "missing" and not m["passed"]


def test_the_median_time_difference_counts_only_matched_cues():
    ref = _doc("s", _REF)
    draft = _doc("s", _GOOD)
    draft["entries"][0]["at"] = 2.0
    draft["entries"][1]["at"] = 1.5
    s = refscore.scene_score(
        ref, draft, _answer(["covered", "missing"], ["supported", "supported"]), 15.0, 0.3
    )
    assert s["dt_median"] == 2.0


def test_score_run_writes_ids_and_numbers_only_and_picks_two_spots_per_scored_scene(tmp_path):
    data, drafts = _setup(tmp_path, _GOOD)
    r = refscore.score_run(
        data,
        "ch1",
        drafts,
        "2026-12-21T01:02:03Z",
        15.0,
        0.3,
        judge_fn=lambda *a, **k: _answer(["covered", "covered"], ["supported", "supported"]),
        rng=random.Random(0),
    )
    assert r["scenes"]["ch1-s002"]["status"] == "missing" and not r["passed"]
    assert len([s for s in r["spot"] if s["scene"] == "ch1-s001"]) == 2
    assert r["run"] == "2026-12-21T010203Z" and r["reference"] == "v1"
    text = (data / "ch1" / "scores" / "2026-12-21T010203Z.json").read_text(encoding="utf-8")
    assert "bridge" not in text and "lantern" not in text


def test_score_run_passes_the_descriptions_in_file_order(tmp_path):
    data, drafts = _setup(tmp_path, _GOOD)
    d = data / "ch1-s001" / "describe"
    d.mkdir()
    (d / "b.json").write_text(json.dumps({"text": "Second shot."}), encoding="utf-8")
    (d / "a.json").write_text(json.dumps({"text": "First shot."}), encoding="utf-8")
    (d / "c.json").write_text(json.dumps({"nope": 1}), encoding="utf-8")
    seen = []

    def fake(ref, draft, descriptions, n=6):
        seen.append(descriptions)
        return _answer(["covered", "covered"], ["supported", "supported"])

    refscore.score_run(data, "ch1", drafts, "t", 15.0, 0.3, judge_fn=fake)
    assert seen == [["First shot.", "Second shot."]]


def test_a_run_where_every_scene_passes_passes(tmp_path):
    data, drafts = _setup(tmp_path, _GOOD)
    (drafts / "ch1-s002").mkdir()
    (drafts / "ch1-s002" / "pass2.json").write_text(
        json.dumps(_doc("ch1-s002", _GOOD, producer=None)), encoding="utf-8"
    )
    r = refscore.score_run(
        data, "ch1", drafts, "t", 15.0, 0.3,
        judge_fn=lambda *a, **k: _answer(["covered", "covered"], ["supported", "supported"]),
    )  # fmt: skip
    assert r["passed"]


def _cli_args(tmp_path):
    return ["reference", "score", "--data", str(tmp_path / "data"), "--chapter", "ch1",
            "--draft", str(tmp_path / "drafts")]  # fmt: skip


def test_the_cli_prints_a_line_per_scene_and_a_summary(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, _GOOD)
    monkeypatch.setattr(
        refscore.judge,
        "judge",
        lambda *a, **k: _answer(["covered", "covered"], ["supported", "supported"]),
    )
    assert cli.main(_cli_args(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "ch1-s001 scored coverage=1.0 false=0 fit=0 concise=5 timely=5 unneeded=0 pass" in out
    assert "ch1-s002 missing" in out and "FAIL" in out
    assert "not passed; 2 spot checks to answer" in out
    assert "bridge" not in out


def test_the_cli_fit_check_uses_the_measured_speech_rate(tmp_path, monkeypatch, capsys):
    data, drafts = _setup(tmp_path, _GOOD)
    path = drafts / "ch1-s001" / "pass2.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["entries"][0]["room"] = 10.0  # 25 characters: fits at the fallback rate, not at 1 char/s
    path.write_text(json.dumps(doc), encoding="utf-8")
    (data / "review").mkdir()
    (data / "review" / "speech-rate.json").write_text(
        json.dumps({"chars_per_s": 1.0}), encoding="utf-8"
    )
    monkeypatch.setattr(
        refscore.judge,
        "judge",
        lambda *a, **k: _answer(["covered", "covered"], ["supported", "supported"]),
    )
    assert cli.main(_cli_args(tmp_path)) == 0
    assert "ch1-s001 scored coverage=1.0 false=0 fit=1 " in capsys.readouterr().out


def test_the_cli_maps_a_usage_limit_to_exit_3(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, _GOOD)

    def boom(*a, **k):
        raise claude_writer.Limit("x")

    monkeypatch.setattr(refscore.judge, "judge", boom)
    assert cli.main(_cli_args(tmp_path)) == 3
    assert "reference: usage limit" in capsys.readouterr().err


def test_the_cli_prints_only_the_reason_of_a_failed_job(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, _GOOD)

    def boom(*a, **k):
        raise JobFailed("model_error", "secret text from the model", False)

    monkeypatch.setattr(refscore.judge, "judge", boom)
    assert cli.main(_cli_args(tmp_path)) == 1
    err = capsys.readouterr().err
    assert "model_error" in err and "secret" not in err


def test_the_cli_prints_the_code_when_there_is_no_reference(tmp_path, capsys):
    (tmp_path / "data").mkdir()
    assert cli.main(_cli_args(tmp_path)) == 1
    assert "no_reference" in capsys.readouterr().err


def _run_file(data, run_id, passed, spot, **extra):
    f = data / "ch1" / "scores"
    f.mkdir(parents=True, exist_ok=True)
    (data / "ch1" / "reference" / "v1").mkdir(parents=True, exist_ok=True)
    doc = {"run": run_id, "passed": passed, "reference": "v1", "scenes": {}, "spot": spot, **extra}
    (f / f"{run_id}.json").write_text(json.dumps(doc), encoding="utf-8")


def _scored(drafts):
    """The run-file fields spot reads: the draft folder and the draft's recorded hash."""
    raw = (drafts / "ch1-s001" / "pass2.json").read_bytes()
    return {
        "draft": str(drafts),
        "scenes": {"ch1-s001": {"draft_sha256": hashlib.sha256(raw).hexdigest()}},
    }


def _spot(kind, sid, agree=None, verdict="covered"):
    return {"scene": "ch1-s001", "kind": kind, "id": sid, "verdict": verdict, "agree": agree}


def test_gate_with_no_score_run_fails(tmp_path):
    assert refscore.gate(tmp_path, "ch1") == (False, "no score run")


def test_gate_needs_the_latest_run_passed(tmp_path):
    _run_file(tmp_path, "2026-12-21T010000Z", False, [])
    assert refscore.gate(tmp_path, "ch1") == (False, "latest run not passed")


def test_gate_needs_the_latest_run_passed_and_its_spots_answered(tmp_path):
    _run_file(tmp_path, "2026-12-21T010000Z", True, [{"agree": None}])
    assert refscore.gate(tmp_path, "ch1") == (False, "spot checks unanswered")
    refscore.answer_spot(tmp_path, "ch1", "2026-12-21T010000Z", 0, True)
    assert refscore.gate(tmp_path, "ch1") == (True, "passed")


def test_gate_fails_when_the_judge_disagrees_with_the_maintainer_too_often(tmp_path):
    _run_file(tmp_path, "2026-12-20T010000Z", False, [{"agree": False}] * 3 + [{"agree": True}])
    _run_file(tmp_path, "2026-12-21T010000Z", True, [{"agree": True}])
    ok, why = refscore.gate(tmp_path, "ch1")
    assert not ok and why.startswith("judge agreement 0.4")


def test_gate_passes_at_exactly_the_trust_level(tmp_path):
    no = {**_spot("claims", "silent:1", agree=False, verdict="supported"), "correct": "unneeded"}
    run = _run(claims={"silent:1": "supported"}, spot=[{"agree": True}] * 4 + [no])
    _run_file(tmp_path, "2026-12-21T010000Z", True, **run)
    assert refscore.agreement(tmp_path, "ch1") == 0.8
    assert refscore.gate(tmp_path, "ch1") == (True, "passed")


def _run(claims, spot, coverage=None, passed=True, **scene):
    """The parts of a run file the gate re-scores: one scored scene's verdicts and numbers, and the spot checks."""
    s = {"status": "scored", "fit": 0, "concise": 4, "timely": 5, "passed": passed,
         "verdicts": {"coverage": coverage or {"silent:1": "covered"}, "claims": claims}, **scene}  # fmt: skip
    return {"spot": spot, "scenes": {"ch1-s001": s}}


def _no(kind, verdict, correct, sid="silent:1"):
    return {**_spot(kind, sid, agree=False, verdict=verdict), "correct": correct}


_YES = [{"agree": True}] * 9  # enough agreement that one no does not end the judge's trust


# ADR 0144: the maintainer's verdict replaces the judge's
def test_a_false_claim_the_maintainer_calls_unneeded_or_supported_no_longer_fails_the_scene(
    tmp_path,
):
    for n, right in enumerate(("unneeded", "supported")):
        spot = [*_YES, _no("claims", "false", right)]
        run = _run({"silent:1": "false"}, spot, passed=False)
        _run_file(tmp_path, f"2026-12-21T01000{n}Z", False, **run)
        assert refscore.gate(tmp_path, "ch1") == (True, "passed")


def test_a_supported_claim_the_maintainer_calls_false_fails_the_scene(tmp_path):
    spot = [*_YES, _no("claims", "supported", "false")]
    _run_file(tmp_path, "2026-12-21T010000Z", True, **_run({"silent:1": "supported"}, spot))
    assert refscore.gate(tmp_path, "ch1") == (False, "latest run not passed")


def test_a_covered_cue_the_maintainer_calls_missing_fails_the_scene(tmp_path):
    spot = [*_YES, _no("coverage", "covered", "missing")]
    _run_file(tmp_path, "2026-12-21T010000Z", True, **_run({"silent:1": "supported"}, spot))
    assert refscore.gate(tmp_path, "ch1") == (False, "latest run not passed")


def test_one_corrected_claim_does_not_excuse_another_failure(tmp_path):
    spot = [*_YES, _no("claims", "false", "unneeded")]
    two = {"silent:1": "false", "silent:2": "false"}
    _run_file(tmp_path, "2026-12-21T010000Z", False, **_run(two, spot, passed=False))
    assert not refscore.gate(tmp_path, "ch1")[0]
    run = _run({"silent:1": "false"}, spot, passed=False, concise=2)
    _run_file(tmp_path, "2026-12-21T020000Z", False, **run)
    assert not refscore.gate(tmp_path, "ch1")[0]
    run = _run({"silent:1": "false"}, spot, passed=False)
    run["scenes"]["ch1-s002"] = {"status": "missing", "passed": False}
    _run_file(tmp_path, "2026-12-21T030000Z", False, **run)
    assert not refscore.gate(tmp_path, "ch1")[0]


def test_a_no_without_the_right_verdict_is_an_unanswered_spot_check(tmp_path):
    for n, no in enumerate(
        (
            _spot("claims", "silent:1", agree=False, verdict="supported"),  # saved before ADR 0144
            _no("claims", "supported", "missing"),  # a coverage verdict on a claim
            _no("claims", "supported", "supported"),  # a no that names the judge's own verdict
        )
    ):
        run = _run({"silent:1": "supported"}, [*_YES, no])
        _run_file(tmp_path, f"2026-12-21T01000{n}Z", True, **run)
        assert refscore.gate(tmp_path, "ch1") == (False, "spot checks unanswered")


def test_a_correction_keeps_the_judges_verdict_beside_it(tmp_path):
    run = _run({"silent:1": "false"}, [_spot("claims", "silent:1", verdict="false")], passed=False)
    _run_file(tmp_path, "2026-12-21T010000Z", False, **run)
    refscore.answer_spot(tmp_path, "ch1", "2026-12-21T010000Z", 0, False, "unneeded")
    doc = refscore.latest_run(tmp_path, "ch1")
    assert doc["scenes"]["ch1-s001"]["verdicts"]["claims"] == {"silent:1": "false"}
    assert doc["spot"][0]["verdict"] == "false" and doc["spot"][0]["correct"] == "unneeded"
    refscore.answer_spot(tmp_path, "ch1", "2026-12-21T010000Z", 0, True)  # changed their mind
    assert "correct" not in refscore.latest_run(tmp_path, "ch1")["spot"][0]


def test_unneeded_claims_are_counted_and_do_not_fail_a_scene():
    s = _score(_answer(["covered", "covered"], ["supported", "unneeded"]))
    assert s["unneeded"] == 1 and s["passed"]


def test_every_false_claim_becomes_a_spot_check_on_top_of_the_two_random_ones(tmp_path):
    data, drafts = _setup(tmp_path, _GOOD)
    judged = lambda *a, **k: _answer(["covered", "covered"], ["false", "false"])
    for seed in range(5):
        r = refscore.score_run(
            data, "ch1", drafts, "t", 15.0, 0.3, judge_fn=judged, rng=random.Random(seed)
        )
        got = [(s["kind"], s["id"]) for s in r["spot"]]
        assert len(got) == len(set(got)) == 4
        assert {("claims", "silent:1"), ("claims", "silent:2")} <= set(got)


def test_spot_asks_a_saved_no_again_and_reports_the_scene_with_the_answer(
    tmp_path, monkeypatch, capsys
):
    data, drafts = _setup(tmp_path, _GOOD)
    run = _run(
        {"silent:1": "false"},
        [*_YES, _spot("claims", "silent:1", agree=False, verdict="false")],
        passed=False,
    )
    run["scenes"]["ch1-s001"] |= _scored(drafts)["scenes"]["ch1-s001"]
    _run_file(data, "2026-12-21T010000Z", False, draft=str(drafts), **run)
    answers, prompts = iter(["n", "f", "x", "u"]), []  # f is the judge's own verdict: asked again
    monkeypatch.setattr("builtins.input", lambda p="": prompts.append(p) or next(answers))
    assert cli.main(["reference", "spot", "--data", str(data), "--chapter", "ch1"]) == 0
    out = capsys.readouterr().out
    assert prompts[1:] == ["Right verdict? [supported/unneeded] "] * 3
    assert refscore.latest_run(data, "ch1")["spot"][-1]["correct"] == "unneeded"
    assert "ch1-s001 with your verdicts: false=0 unneeded=1 pass" in out
    assert "reference gate: passed" in out


def test_a_whole_chapter_run_is_refused_until_the_gate_passes(tmp_path, capsys):
    rc = cli.main(["run", "--data", str(tmp_path), "--chapter", "ch1", "--table", str(tmp_path)])
    assert rc == 1 and "reference gate: no score run" in capsys.readouterr().err


def test_a_scene_run_is_not_gated(tmp_path, capsys):
    argv = ["run", "--data", str(tmp_path), "--chapter", "ch1", "--table", str(tmp_path)]
    cli.main([*argv, "--scene", "ch1-s001"])
    assert "reference gate" not in capsys.readouterr().err


def test_an_out_run_without_a_scene_is_gated_too(tmp_path, capsys):
    argv = ["run", "--data", str(tmp_path), "--chapter", "ch1", "--table", str(tmp_path)]
    rc = cli.main([*argv, "--out", str(tmp_path / "o")])
    assert rc == 1 and "reference gate: no score run" in capsys.readouterr().err


def test_the_gate_command_prints_the_reason_and_sets_the_exit_code(tmp_path, capsys):
    args = ["reference", "gate", "--data", str(tmp_path), "--chapter", "ch1"]
    assert cli.main(args) == 1
    assert "reference gate: no score run" in capsys.readouterr().out
    _run_file(tmp_path, "2026-12-21T010000Z", True, [{"agree": True}])
    assert cli.main(args) == 0
    assert "reference gate: passed" in capsys.readouterr().out


def test_spot_asks_each_unanswered_spot_and_records_the_answer(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, _GOOD)
    data, drafts = tmp_path / "data", tmp_path / "drafts"
    spots = [_spot("coverage", "silent:1"), _spot("claims", "silent:1", verdict="false"),
             _spot("coverage", "silent:2", agree=True)]  # fmt: skip
    _run_file(data, "2026-12-21T010000Z", True, spots, **_scored(drafts))
    answers = iter(["y", "n", "supported"])
    prompts = []
    monkeypatch.setattr("builtins.input", lambda p="": prompts.append(p) or next(answers))
    rc = cli.main(["reference", "spot", "--data", str(data), "--chapter", "ch1"])
    out = capsys.readouterr().out
    assert rc == 0 and len(prompts) == 3 and prompts[0] == "Agree with the judge? [y/n] "
    assert "A woman crosses the bridge." in out and "covered" in out
    saved = json.loads((data / "ch1/scores/2026-12-21T010000Z.json").read_text())["spot"]
    assert [s["agree"] for s in saved] == [True, False, True]


def test_spot_asks_again_on_an_unclear_answer(tmp_path, monkeypatch):
    _setup(tmp_path, _GOOD)
    data = tmp_path / "data"
    _run_file(data, "2026-12-21T010000Z", True, [_spot("coverage", "silent:1")])
    answers = iter(["maybe", "Y"])
    monkeypatch.setattr("builtins.input", lambda p="": next(answers))
    assert cli.main(["reference", "spot", "--data", str(data), "--chapter", "ch1"]) == 0
    saved = json.loads((data / "ch1/scores/2026-12-21T010000Z.json").read_text())["spot"]
    assert saved[0]["agree"] is True


def test_spot_has_no_draft_option_it_reads_the_scored_folder_from_the_run(capsys):
    try:
        cli.main(["reference", "spot", "--data", "d", "--chapter", "ch1", "--draft", "x"])
    except SystemExit:
        pass
    assert "unrecognized arguments: --draft" in capsys.readouterr().err


def test_spot_refuses_a_draft_that_changed_since_it_was_scored(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, _GOOD)
    data, drafts = tmp_path / "data", tmp_path / "drafts"
    spots = [_spot("claims", "silent:1", verdict="false")]
    _run_file(data, "2026-12-21T010000Z", True, spots, **_scored(drafts))
    path = drafts / "ch1-s001" / "pass2.json"
    path.write_text(path.read_text(encoding="utf-8") + " ", encoding="utf-8")
    monkeypatch.setattr("builtins.input", lambda p="": "y")
    assert cli.main(["reference", "spot", "--data", str(data), "--chapter", "ch1"]) == 1
    err = capsys.readouterr().err
    assert "draft_changed:ch1-s001" in err
    saved = json.loads((data / "ch1/scores/2026-12-21T010000Z.json").read_text())["spot"]
    assert saved[0]["agree"] is None


def test_spot_on_a_claims_spot_of_a_run_without_a_draft_folder_is_refused(tmp_path, capsys):
    _setup(tmp_path, _GOOD)
    data = tmp_path / "data"
    _run_file(data, "2026-12-21T010000Z", True, [_spot("claims", "silent:1", verdict="false")])
    assert cli.main(["reference", "spot", "--data", str(data), "--chapter", "ch1"]) == 1
    assert "no_draft_folder" in capsys.readouterr().err


def test_gate_fails_when_the_reference_changed_since_the_latest_run(tmp_path):
    _run_file(tmp_path, "2026-12-21T010000Z", True, [{"agree": True}])
    assert refscore.gate(tmp_path, "ch1") == (True, "passed")
    (tmp_path / "ch1" / "reference" / "v2").mkdir()
    assert refscore.gate(tmp_path, "ch1") == (False, "reference changed since the latest run")


def test_gate_fails_when_there_is_no_reference_at_all(tmp_path):
    _run_file(tmp_path, "2026-12-21T010000Z", True, [{"agree": True}])
    (tmp_path / "ch1" / "reference" / "v1").rmdir()
    assert refscore.gate(tmp_path, "ch1") == (False, "reference changed since the latest run")


def test_gate_fails_when_a_run_that_named_no_reference_meets_none(tmp_path):
    _run_file(tmp_path, "2026-12-21T010000Z", True, [{"agree": True}], reference=None)
    (tmp_path / "ch1" / "reference" / "v1").rmdir()
    assert refscore.gate(tmp_path, "ch1") == (False, "reference changed since the latest run")


def test_gate_fails_when_the_latest_run_has_no_spot_checks(tmp_path):
    _run_file(tmp_path, "2026-12-21T010000Z", True, [])
    assert refscore.gate(tmp_path, "ch1") == (False, "no spot checks")


def test_earlier_answers_do_not_stand_in_for_a_latest_run_with_no_spot_checks(tmp_path):
    _run_file(tmp_path, "2026-12-20T010000Z", False, [{"agree": True}] * 3)
    _run_file(tmp_path, "2026-12-21T010000Z", True, [])
    assert refscore.gate(tmp_path, "ch1") == (False, "no spot checks")


def test_a_draft_with_the_reference_hash_is_not_a_draft_even_without_the_hand_marker(tmp_path):
    data, drafts = _setup(tmp_path, _GOOD)
    raw = json.dumps(_doc("ch1-s001", _GOOD, producer=None)).encode()
    v1 = data / "ch1" / "reference" / "v1"
    (v1 / "ch1-s001.json").write_bytes(raw)
    m = json.loads((v1 / "manifest.json").read_text(encoding="utf-8"))
    m["scenes"]["ch1-s001"]["sha256"] = hashlib.sha256(raw).hexdigest()
    (v1 / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    (drafts / "ch1-s001" / "pass2.json").write_bytes(raw)
    r = refscore.score_run(data, "ch1", drafts, "t", 15.0, 0.3, judge_fn=lambda *a, **k: None)
    assert r["scenes"]["ch1-s001"]["status"] == "not_a_draft"


def _scene_status(tmp_path, draft_doc=None, copy_reference=False):
    data, drafts = _setup(tmp_path, _GOOD)
    path = drafts / "ch1-s001" / "pass2.json"
    if copy_reference:
        path.write_bytes((data / "ch1/reference/v1/ch1-s001.json").read_bytes())
    elif draft_doc is not None:
        path.write_text(json.dumps(draft_doc), encoding="utf-8")
    calls = []

    def fake(*a, **k):
        calls.append(1)
        return _answer(["covered", "covered"], ["supported", "supported"])

    r = refscore.score_run(data, "ch1", drafts, "t", 15.0, 0.3, judge_fn=fake)
    return r, calls, path


def test_a_hand_made_draft_is_not_a_draft(tmp_path):
    r, calls, _ = _scene_status(tmp_path, _doc("ch1-s001", _GOOD, producer="hand"))
    s = r["scenes"]["ch1-s001"]
    assert s["status"] == "not_a_draft" and not s["passed"] and not r["passed"] and not calls


def test_a_copy_of_the_reference_is_not_a_draft(tmp_path):
    r, calls, _ = _scene_status(tmp_path, copy_reference=True)
    assert r["scenes"]["ch1-s001"]["status"] == "not_a_draft" and not calls


def test_a_draft_that_names_another_scene_is_not_a_draft(tmp_path):
    r, calls, _ = _scene_status(tmp_path, _doc("ch1-s002", _GOOD, producer=None))
    assert r["scenes"]["ch1-s001"]["status"] == "not_a_draft" and not calls


def test_the_run_file_records_each_drafts_hash_and_the_draft_folder(tmp_path):
    r, _, path = _scene_status(tmp_path)
    want = hashlib.sha256(path.read_bytes()).hexdigest()
    assert r["scenes"]["ch1-s001"]["draft_sha256"] == want
    assert r["draft"] == str(path.parent.parent)
    saved = json.loads((tmp_path / "data/ch1/scores/t.json").read_text(encoding="utf-8"))
    assert saved["scenes"]["ch1-s001"]["draft_sha256"] == want and saved["draft"] == r["draft"]


def test_the_run_file_stores_the_draft_folder_as_an_absolute_path(tmp_path, monkeypatch):
    data, drafts = _setup(tmp_path, _GOOD)
    monkeypatch.chdir(tmp_path)
    r = refscore.score_run(
        data, "ch1", Path("drafts"), "t", 15.0, 0.3, judge_fn=lambda *a, **k: None
    )
    assert Path(r["draft"]).is_absolute() and Path(r["draft"]) == drafts.resolve()


def test_a_draft_file_is_read_once_and_hashed_as_parsed(tmp_path, monkeypatch):
    data, drafts = _setup(tmp_path, _GOOD)
    path = drafts / "ch1-s001" / "pass2.json"
    variants = [
        json.dumps(_doc("ch1-s001", [f"Version {n}."], producer=None)).encode() for n in "AB"
    ]
    reads = []

    def nth():  # every read of the draft returns a different file, as if it changed between reads
        reads.append(1)
        return variants[min(len(reads), 2) - 1]

    real_bytes, real_text = Path.read_bytes, Path.read_text
    monkeypatch.setattr(Path, "read_bytes", lambda s: nth() if s == path else real_bytes(s))
    monkeypatch.setattr(
        Path, "read_text", lambda s, *a, **k: nth().decode() if s == path else real_text(s, *a, **k)
    )
    seen = []

    def fake(ref, d, descriptions, **k):
        seen.append(d["entries"][0]["brief"])

    r = refscore.score_run(data, "ch1", drafts, "t", 15.0, 0.3, judge_fn=fake)
    assert len(reads) == 1 and seen == ["Version A."]
    assert r["scenes"]["ch1-s001"]["draft_sha256"] == hashlib.sha256(variants[0]).hexdigest()


def test_the_run_file_records_the_judge_version(tmp_path):
    data, drafts = _setup(tmp_path, _GOOD)
    r = refscore.score_run(data, "ch1", drafts, "t", 15.0, 0.3, judge_fn=lambda *a, **k: None)
    assert r["judge"] == judge.VERSION
    saved = json.loads((data / "ch1/scores/t.json").read_text(encoding="utf-8"))
    assert saved["judge"] == judge.VERSION


def test_agreement_counts_only_runs_of_the_current_judge_version(tmp_path, monkeypatch):
    _run_file(tmp_path, "2026-12-19T010000Z", False, [{"agree": False}] * 4, judge="judge-v1")
    _run_file(tmp_path, "2026-12-20T010000Z", False, [{"agree": False}] * 2)  # no field: judge-v1
    _run_file(tmp_path, "2026-12-21T010000Z", True, [{"agree": True}] * 3, judge="judge-v2")
    assert refscore.agreement(tmp_path, "ch1") == 0.0  # the current judge is judge-v1
    monkeypatch.setattr(judge, "VERSION", "judge-v2")
    assert refscore.agreement(tmp_path, "ch1") == 1.0
    assert refscore.gate(tmp_path, "ch1") == (True, "passed")


def test_gate_refuses_a_latest_run_scored_by_an_older_judge(tmp_path, monkeypatch):
    _run_file(tmp_path, "2026-12-21T010000Z", True, [{"agree": True}] * 4, judge="judge-v0")
    assert refscore.gate(tmp_path, "ch1") == (
        False,
        "latest run scored by an older judge; score again",
    )
    # a run without the field is judge-v1: fine now, older once the judge moves to v2
    _run_file(tmp_path, "2026-12-22T010000Z", True, [{"agree": True}] * 4)
    assert refscore.gate(tmp_path, "ch1") == (True, "passed")
    monkeypatch.setattr(judge, "VERSION", "judge-v2")
    assert refscore.gate(tmp_path, "ch1") == (
        False,
        "latest run scored by an older judge; score again",
    )


def test_a_run_without_a_judge_field_counts_as_judge_v1(tmp_path):
    _run_file(tmp_path, "2026-12-21T010000Z", True, [{"agree": True}] * 4 + [{"agree": False}])
    assert refscore.agreement(tmp_path, "ch1") == 0.8


def test_a_multi_sentence_fragment_brief_is_a_fit_problem():
    assert refscore.fit_problems(_doc("s", ["The hall is dark and quiet. Rain."]), 15.0, 0.3) == 1


def test_a_brief_over_the_sentence_cap_is_a_fit_problem():
    a, b, c = "The hall is dark and quiet.", "A woman crosses the bridge.", "She drops a lantern."
    two, three = f"{a} {b}", f"{a} {b} {c}"
    assert refscore.fit_problems(_doc("s", [two]), 1000.0, 0.3) == 0  # fast speech: no gap problem
    assert refscore.fit_problems(_doc("s", [three]), 1000.0, 0.3) == 1


def test_the_score_cli_passes_the_configured_script_run_words(tmp_path, monkeypatch):
    _setup(tmp_path, _GOOD)
    review = tmp_path / "data" / "review"
    review.mkdir()
    (review / "pass2-config.json").write_text(json.dumps({"script_run_words": 9}), encoding="utf-8")
    seen = []
    monkeypatch.setattr(
        refscore.judge, "judge",
        lambda ref, draft, desc, n=6: seen.append(n) or _answer(["covered"] * 2, ["supported"] * 2),
    )  # fmt: skip
    cli.main(_cli_args(tmp_path))
    assert seen == [9]


def test_judge_payload_uses_the_given_run_length():
    from fleet_worker.pass2 import judge

    ref = {"entries": [], "checks": {"script": ["one two three four five six"]}}
    text = "Gate. one two three four five six here."
    assert judge.payload(ref, {}, [text], n=6)["shots"] == ["Gate."]
    assert judge.payload(ref, {}, [text], n=7)["shots"] == [text]


def test_spot_help_warns_that_it_prints_scene_text(capsys):
    try:
        cli.main(["reference", "--help"])
    except SystemExit:
        pass
    assert "never through an agent" in " ".join(capsys.readouterr().out.split())


# ---- a chapter with no score run of its own (ADR 0149) ----
def _scored_chapter(data, chapter, run_id="2026-12-21T010000Z", passed=True, **extra):
    folder = data / chapter / "scores"
    folder.mkdir(parents=True, exist_ok=True)
    (data / chapter / "reference" / "v1").mkdir(parents=True, exist_ok=True)
    doc = {"run": run_id, "passed": passed, "reference": "v1", "scenes": {},
           "spot": [{"agree": True}], "writer": f"sonnet {refscore.PROMPT}", **extra}  # fmt: skip
    (folder / f"{run_id}.json").write_text(json.dumps(doc), encoding="utf-8")


def test_a_chapter_without_a_score_run_uses_the_scored_chapters(tmp_path):
    _scored_chapter(tmp_path, "ch1")
    assert refscore.gate(tmp_path, "ch2") == (True, "passed (scored on ch1)")


def test_a_chapters_own_score_run_wins_over_another_chapters(tmp_path):
    _scored_chapter(tmp_path, "ch1")
    _scored_chapter(tmp_path, "ch2", passed=False)
    assert refscore.gate(tmp_path, "ch2") == (False, "latest run not passed")


def test_a_borrowed_score_needs_that_chapters_gate_to_pass(tmp_path):
    _scored_chapter(tmp_path, "ch1", passed=False)
    assert refscore.gate(tmp_path, "ch2") == (False, "ch1: latest run not passed")


def test_the_newest_score_run_is_borrowed_even_when_an_older_one_passed(tmp_path):
    _scored_chapter(tmp_path, "ch1")
    _scored_chapter(tmp_path, "ch2", run_id="2026-12-22T010000Z", passed=False)
    assert refscore.gate(tmp_path, "ch3") == (False, "ch2: latest run not passed")


def test_a_score_of_another_writer_prompt_is_not_borrowed(tmp_path):
    _scored_chapter(tmp_path, "ch1", writer="sonnet pass2-v0")
    why = "ch1 was scored with another writer (sonnet pass2-v0)"
    assert refscore.gate(tmp_path, "ch2") == (False, why)


def test_a_run_without_a_writer_was_written_by_v8(tmp_path, monkeypatch):
    _scored_chapter(tmp_path, "ch1", writer=None)
    monkeypatch.setattr(refscore, "PROMPT", "pass2-v8")
    assert refscore.gate(tmp_path, "ch2")[0]
    monkeypatch.setattr(refscore, "PROMPT", "pass2-v9")
    assert not refscore.gate(tmp_path, "ch2")[0]


def test_a_score_run_records_the_prompt_that_wrote_the_drafts(tmp_path):
    data, drafts = _setup(tmp_path, ["A.", "B."])

    def score():
        return refscore.score_run(
            data, "ch1", drafts, "t", 15.0, 0.3, judge_fn=lambda *a, **k: None
        )["writer"]

    assert score() == "sonnet pass2-v8"
    (drafts / "ch1-s002").mkdir()
    other = _doc("ch1-s002", ["A.", "B."], producer=None) | {"prompt_version": "pass2-v0"}
    (drafts / "ch1-s002" / "pass2.json").write_text(json.dumps(other), encoding="utf-8")
    assert score() == "mixed"  # matches no writer, so nothing borrows it


def test_the_local_writer_does_not_borrow_sonnets_score(tmp_path, capsys):
    _scored_chapter(tmp_path, "ch1")
    argv = ["run", "--data", str(tmp_path), "--chapter", "ch2", "--table", str(tmp_path)]
    assert cli.main([*argv, "--writer", "local"]) == 1
    assert "reference gate: ch1 was scored with another writer" in capsys.readouterr().err


def test_a_backup_folder_is_not_a_scored_chapter(tmp_path):
    _scored_chapter(tmp_path, "backup-ch1", run_id="2026-12-22T010000Z")
    assert refscore.gate(tmp_path, "ch2") == (False, "no score run")
    _scored_chapter(tmp_path, "ch1", passed=False)
    assert refscore.gate(tmp_path, "ch2") == (False, "ch1: latest run not passed")


def test_an_unreadable_latest_run_keeps_the_gate_shut_and_says_so(tmp_path):
    _scored_chapter(tmp_path, "ch1")
    (tmp_path / "ch1" / "scores" / "2026-12-22T010000Z.json").write_text("{", encoding="utf-8")
    assert refscore.gate(tmp_path, "ch1") == (False, "latest run unreadable")
    assert refscore.gate(tmp_path, "ch2") == (False, "ch1: latest run unreadable")


NO = {"agree": False, "kind": "claims", "id": "c1", "verdict": "supported", "correct": "false"}


@pytest.mark.parametrize(
    "bad",
    [
        {"spot": None},
        {"spot": 3},
        {"spot": ["x"]},
        {"spot": {"a": 1}},
        {"spot": [NO]},  # names no scene
        {"spot": [NO | {"scene": "ch1-s001"}], "scenes": []},
        {"spot": [NO | {"scene": "ch1-s001"}], "scenes": {"ch1-s001": {"status": "scored"}}},
    ],
)
def test_a_score_run_of_the_wrong_shape_keeps_the_gate_shut_and_says_so(tmp_path, bad):
    _scored_chapter(tmp_path, "ch1", **bad)
    assert refscore.gate(tmp_path, "ch1") == (False, "a score run is damaged")
    assert refscore.gate(tmp_path, "ch2") == (False, "ch1: a score run is damaged")


def test_a_damaged_older_run_keeps_the_gate_shut_too(tmp_path):
    _scored_chapter(tmp_path, "ch1", run_id="2026-12-20T010000Z", spot=None, judge=judge.VERSION)
    _scored_chapter(tmp_path, "ch1", judge=judge.VERSION)
    assert refscore.gate(tmp_path, "ch1") == (False, "a score run is damaged")


@pytest.mark.parametrize("bad", [{"writer": ""}, {"writer": {}}, {"passed": "false"}])
def test_a_damaged_field_does_not_read_as_a_pass(tmp_path, bad):
    _scored_chapter(tmp_path, "ch1", **bad)
    assert not refscore.gate(tmp_path, "ch2")[0]


def test_drafts_of_two_models_are_recorded_as_mixed(tmp_path):
    data, drafts = _setup(tmp_path, ["A.", "B."])
    (drafts / "ch1-s002").mkdir()
    other = _doc("ch1-s002", ["A.", "B."], producer=None) | {"model": "another-model"}
    (drafts / "ch1-s002" / "pass2.json").write_text(json.dumps(other), encoding="utf-8")
    run = refscore.score_run(data, "ch1", drafts, "t", 15.0, 0.3, judge_fn=lambda *a, **k: None)
    assert run["writer"] == "mixed"


def test_the_local_writer_borrows_a_score_of_its_own_model(tmp_path, monkeypatch):
    model = cli._lock_model()[0]  # the name a local draft, and so its score run, records
    _scored_chapter(tmp_path, "ch1", writer=f"{model} {refscore.PROMPT}")
    monkeypatch.setattr(cli, "_run", lambda a: 0)
    argv = ["run", "--data", str(tmp_path), "--chapter", "ch2", "--table", str(tmp_path)]
    assert cli.main([*argv, "--writer", "local"]) == 0
    assert cli.main([*argv, "--writer", "sonnet"]) == 1
