import json
import subprocess

from fleet_worker.pass2 import judge

REF = {
    "entries": [
        {
            "id": "silent:1",
            "type": "silent",
            "at": 1.0,
            "brief": "A woman crosses the bridge.",
            "full": "x",
        },
        {
            "id": "silent:2",
            "type": "silent",
            "at": 4.0,
            "brief": "She drops a red lantern.",
            "full": "y",
        },
    ],
    "checks": {"script": ["Nobody will ever cross this bridge again my friend."]},
}
DRAFT = {
    "entries": [
        {
            "id": "silent:1",
            "type": "silent",
            "at": 1.2,
            "brief": "A woman walks over a bridge.",
            "full": "z",
        }
    ]
}
GOOD = {
    "coverage": [
        {"ref": "silent:1", "verdict": "covered"},
        {"ref": "silent:2", "verdict": "missing"},
    ],
    "claims": [{"draft": "silent:1", "verdict": "supported"}],
    "concise": 4,
    "timely": 5,
}


def _run(*answers):
    calls = []

    def run(cmd, **kw):
        calls.append(kw["input"])
        a = answers[min(len(calls), len(answers)) - 1]
        ev = {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "structured_output": a,
            "usage": {},
            "modelUsage": {},
            "duration_ms": 1,
        }
        return subprocess.CompletedProcess(cmd, 0, json.dumps(ev) + "\n", "")

    run.calls = calls
    return run


def test_a_valid_answer_comes_back_as_is():
    assert judge.judge(REF, DRAFT, [], run=_run(GOOD)) == GOOD


def test_an_answer_skipping_a_reference_cue_is_retried_then_unscored():
    bad = dict(GOOD, coverage=GOOD["coverage"][:1])
    run = _run(bad, bad)
    assert judge.judge(REF, DRAFT, [], run=run) is None
    assert len(run.calls) == 2


def test_a_duplicate_or_unknown_id_is_invalid():
    dup = dict(GOOD, claims=GOOD["claims"] * 2)
    unknown = dict(GOOD, claims=[{"draft": "silent:9", "verdict": "supported"}])
    assert not judge.valid(dup, ["silent:1", "silent:2"], ["silent:1"])
    assert not judge.valid(unknown, ["silent:1", "silent:2"], ["silent:1"])


def test_a_retry_that_comes_back_valid_is_used():
    bad = dict(GOOD, concise=9)
    assert judge.judge(REF, DRAFT, [], run=_run(bad, GOOD)) == GOOD


def test_shot_descriptions_lose_sentences_that_quote_the_script():
    p = judge.payload(
        REF,
        DRAFT,
        ["A bridge at dusk. He says nobody will ever cross this bridge again my friend."],
    )
    assert p["shots"] == ["A bridge at dusk."]
    assert [c["id"] for c in p["reference"]] == ["silent:1", "silent:2"]


def test_the_retry_call_carries_the_note():
    bad = dict(GOOD, concise=9)
    run = _run(bad, GOOD)
    judge.judge(REF, DRAFT, [], run=run)
    assert "did not list every reference id" not in run.calls[0]
    assert "did not list every reference id" in run.calls[1]


def test_a_bad_claims_verdict_is_invalid():
    bad = dict(GOOD, claims=[{"draft": "silent:1", "verdict": "great"}])
    assert not judge.valid(bad, ["silent:1", "silent:2"], ["silent:1"])


def test_a_bad_coverage_verdict_is_invalid():
    bad = dict(GOOD, coverage=[{"ref": "silent:1", "verdict": "great"}, GOOD["coverage"][1]])
    assert not judge.valid(bad, ["silent:1", "silent:2"], ["silent:1"])


def test_timely_and_concise_must_be_one_to_five():
    ids = (["silent:1", "silent:2"], ["silent:1"])
    for k in ("timely", "concise"):
        for v in (0, 6, 9, "3", 2.5):
            assert not judge.valid(dict(GOOD, **{k: v}), *ids)
        for v in (1, 5):
            assert judge.valid(dict(GOOD, **{k: v}), *ids)


def test_a_malformed_id_is_invalid_not_a_crash():
    ids = (["silent:1", "silent:2"], ["silent:1"])
    no_key = dict(GOOD, claims=[{"verdict": "supported"}])
    non_str = dict(GOOD, coverage=[{"ref": 1, "verdict": "covered"}, GOOD["coverage"][1]])
    not_dict = dict(GOOD, claims=["silent:1"])
    for bad in (no_key, non_str, not_dict):
        assert judge.valid(bad, *ids) is False


def test_the_script_run_is_six_words():
    ref = {"entries": [], "checks": {"script": ["one two three four five six"]}}
    text = "Gate. one two three four five six here. one two three four five seven."
    p = judge.payload(ref, {}, [text])
    assert p["shots"] == ["Gate. one two three four five seven."]


def test_limit_and_job_failed_propagate(monkeypatch):
    from fleet_worker.loop import JobFailed
    from fleet_worker.pass2 import claude_writer

    for exc in (claude_writer.Limit("usage limit"), JobFailed("model_error", "x", True)):

        def boom(*a, _e=exc, **k):
            raise _e

        monkeypatch.setattr(claude_writer, "ask", boom)
        try:
            judge.judge(REF, DRAFT, [])
        except type(exc):
            pass
        else:
            raise AssertionError("did not propagate")


def test_cues_skip_empty_entries_and_omit_a_missing_at():
    doc = {
        "entries": [
            {"id": "a", "type": "silent", "brief": "", "full": ""},
            {"id": "b", "type": "silent", "brief": "B"},
            {"id": "c", "type": "silent", "at": 2, "full": "C"},
        ]
    }
    got = judge.cues(doc)
    assert [c["id"] for c in got] == ["b", "c"]
    assert "at" not in got[0] and got[1]["at"] == 2
    assert got[0]["full"] == "" and got[1]["brief"] == ""
