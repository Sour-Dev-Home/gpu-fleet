import json
import random

from fleet_worker.loop import JobFailed
from fleet_worker.pass2 import claude_writer, cli, reference, refscore


def _doc(sid, briefs, producer="hand", kind="movie"):
    return {
        "schema": "pass2-v2",
        "scene": sid,
        "kind": kind,
        "producer": producer,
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


def test_concise_and_timely_bars_are_four_inclusive():
    ok = _answer(["covered", "covered"], ["supported", "supported"], concise=4, timely=4)
    assert _score(ok)["passed"]
    low_c = _answer(["covered", "covered"], ["supported", "supported"], concise=3, timely=5)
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

    def fake(ref, draft, descriptions):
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
    assert "ch1-s001 scored coverage=1.0 false=0 fit=0 concise=5 timely=5 pass" in out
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
