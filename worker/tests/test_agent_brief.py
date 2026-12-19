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
