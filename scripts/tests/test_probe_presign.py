"""The report logic of scripts/probe-presign.py (the part that needs no AWS)."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "probe_presign", ROOT / "scripts" / "probe-presign.py"
)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)

ALL_REFUSED = {
    "control": 200,
    "wrong_length": 403,
    "wrong_checksum": 400,
    "overwrite": 412,
    "no_if_none_match": 403,
    "glacier": 403,
}


DENIED = {"no_if_none_match": "AccessDenied", "glacier": "AccessDenied"}


def test_all_five_refused_is_exit_0():
    code, lines = probe.verdicts(ALL_REFUSED, DENIED)
    assert code == 0
    assert all(line.startswith("ENFORCED ") for line in lines) and len(lines) == 5


def test_an_accepted_put_without_if_none_match_is_reported():
    code, lines = probe.verdicts(ALL_REFUSED | {"no_if_none_match": 200}, DENIED)
    assert code == 1
    (bad,) = [line for line in lines if line.startswith("NOT ENFORCED")]
    assert "without If-None-Match" in bad


def test_an_accepted_glacier_put_is_reported():
    code, lines = probe.verdicts(ALL_REFUSED | {"glacier": 200}, DENIED)
    assert code == 1 and any("GLACIER" in line and "NOT" in line for line in lines)


def test_a_policy_refusal_needs_the_access_denied_code_not_any_4xx():
    # a 403 SignatureDoesNotMatch (or a 400 from a typo in the probe) is not the bucket policy working
    for name in ("no_if_none_match", "glacier"):
        for code_ in ("SignatureDoesNotMatch", "InvalidArgument", ""):
            code, lines = probe.verdicts(ALL_REFUSED, DENIED | {name: code_})
            assert code == 1 and sum(line.startswith("NOT ENFORCED") for line in lines) == 1


def test_the_error_code_is_read_from_the_xml_body():
    assert probe.error_code("<Error><Code>AccessDenied</Code><Message>x</Message></Error>") == (
        "AccessDenied"
    )
    assert probe.error_code("") == ""


def test_an_accepted_wrong_length_is_reported_and_exit_1():
    code, lines = probe.verdicts(ALL_REFUSED | {"wrong_length": 200}, DENIED)
    assert code == 1
    (bad,) = [line for line in lines if line.startswith("NOT ENFORCED")]
    assert "longer than the signed length" in bad


def test_an_accepted_overwrite_is_reported():
    code, lines = probe.verdicts(ALL_REFUSED | {"overwrite": 200}, DENIED)
    assert code == 1 and any("If-None-Match" in line and "NOT" in line for line in lines)


def test_a_failed_control_makes_the_other_answers_meaningless():
    code, lines = probe.verdicts(ALL_REFUSED | {"control": 403})
    assert code == 2 and len(lines) == 1 and "CONTROL FAILED" in lines[0]
