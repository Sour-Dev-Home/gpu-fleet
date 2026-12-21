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
