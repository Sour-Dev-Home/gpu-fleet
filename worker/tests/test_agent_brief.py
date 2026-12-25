import json

import pytest
from agent_fixtures import brief_bytes
from fleet_worker.agent.brief import BadBrief, parse_brief

BASE = "c" * 40


def test_a_brief_parses():
    b = parse_brief(brief_bytes(BASE, requires=("profile:demo", "ghidra")))
    assert (b.profile, b.base_commit, b.text, b.requires) == (
        "demo",
        BASE,
        "do the thing",
        ("profile:demo", "ghidra"),
    )
    assert b.follow_up_of is None


@pytest.mark.parametrize(
    "raw, code",
    [
        (b"\xff", "not_json"),
        (b"[]", "schema"),
        (json.dumps({"schema": "agent-brief-v2"}).encode(), "schema"),
        (brief_bytes(BASE).replace(b'"demo"', b'"Demo!"'), "profile"),
        (brief_bytes("abc"), "base_commit"),
        (brief_bytes(BASE, text="  "), "text"),
        (brief_bytes(BASE, requires=(1,)), "requires"),
    ],
)
def test_a_bad_brief_names_what_is_wrong(raw, code):
    with pytest.raises(BadBrief) as e:
        parse_brief(raw)
    assert e.value.code == code


def test_a_brief_may_be_report_only():
    assert parse_brief(brief_bytes(BASE, report_only=True)).report_only is True
    assert parse_brief(brief_bytes(BASE, report_only=False)).report_only is False
    assert parse_brief(brief_bytes(BASE)).report_only is False  # a brief without it is as before


@pytest.mark.parametrize("value", ["true", 1, 0, None, []])
def test_report_only_is_a_strict_boolean(value):
    with pytest.raises(BadBrief) as e:
        parse_brief(brief_bytes(BASE, report_only=value))
    assert e.value.code == "report_only"


def test_a_brief_may_come_after_jobs_with_the_after_base():
    b = parse_brief(brief_bytes("after", after=["agent-1", "agent-2"]))
    assert (b.base_commit, b.after) == ("after", ("agent-1", "agent-2"))
    assert parse_brief(brief_bytes(BASE)).after == ()  # a brief without it is as before
    assert (
        parse_brief(brief_bytes(BASE, after=["agent-1"])).base_commit == BASE
    )  # a commit base may name them too


@pytest.mark.parametrize(
    "extra",
    [
        {},  # "after" with nothing to wait for
        {"after": []},
        {"after": "agent-1"},
        {"after": [1]},
        {"after": ["../x"]},
        {"after": ["agent-1", "agent-1"]},
        {"after": [f"agent-{n}" for n in range(11)]},
    ],
)
def test_the_after_base_needs_a_good_after_list(extra):
    with pytest.raises(BadBrief) as e:
        parse_brief(brief_bytes("after", **extra))
    assert e.value.code in ("after", "base_commit")


def test_a_follow_up_brief_parses():
    raw = json.dumps({"schema": "agent-brief-v1", "profile": "demo", "follow_up_of": "agent-1",
                      "message": "fix the conflict", "nonce": "0" * 16}).encode()  # fmt: skip
    b = parse_brief(raw)
    assert (b.follow_up_of, b.message, b.base_commit, b.text) == (
        "agent-1",
        "fix the conflict",
        None,
        None,
    )


@pytest.mark.parametrize(
    "fu, msg, code", [("../x", "m", "follow_up_of"), ("agent-1", " ", "message")]
)
def test_a_bad_follow_up_names_what_is_wrong(fu, msg, code):
    raw = json.dumps(
        {"schema": "agent-brief-v1", "profile": "demo", "follow_up_of": fu, "message": msg}
    ).encode()
    with pytest.raises(BadBrief) as e:
        parse_brief(raw)
    assert e.value.code == code
