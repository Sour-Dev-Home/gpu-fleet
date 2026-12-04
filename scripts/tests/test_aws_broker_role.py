"""Text checks on the AWS broker role (ADR 0025): who may assume it and what it may do. No cloud
call, so a regression fails in CI before anyone runs a plan. Comments are stripped first, so a
comment that mentions a setting cannot satisfy a check."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STACK = ROOT / "infra" / "aws" / "fleet"


def code(name: str) -> str:
    text = (STACK / name).read_text(encoding="utf-8")
    return re.sub(r"(?m)(^|\s)(#|//).*$", "", text)


def block(name: str, header: str) -> str:
    """The text of a block, up to the next top-level block."""
    text = code(name)
    start = text.index(header)
    rest = text[start + len(header) :]
    end = re.search(r"(?m)^(resource|data|variable|output)\b", rest)
    return rest[: end.start()] if end else rest


def trust() -> str:
    return block("broker_role.tf", 'data "aws_iam_policy_document" "broker_trust"')


def permissions() -> str:
    return block("broker_role.tf", 'data "aws_iam_policy_document" "broker_permissions"')


def statements(doc: str) -> list[str]:
    return re.findall(r"statement\s*\{.*?\n  \}", doc, flags=re.DOTALL)


def test_trust_is_google_web_identity_federation_and_nothing_else():
    t = trust()
    assert re.search(r'type\s*=\s*"Federated"', t)
    assert re.search(r'identifiers\s*=\s*\["accounts\.google\.com"\]', t)
    assert re.search(r'actions\s*=\s*\["sts:AssumeRoleWithWebIdentity"\]', t)
    assert len(statements(t)) == 1


def test_trust_pins_the_service_accounts_unique_ids_with_string_equals():
    t = trust()
    # :sub is the service account's unique ID; any other Google identity is refused
    sub = re.search(
        r'condition\s*\{[^}]*test\s*=\s*"StringEquals"[^}]*variable\s*=\s*"accounts\.google\.com:sub"'
        r"[^}]*values\s*=\s*var\.broker_google_sa_unique_id",
        t,
        flags=re.DOTALL,
    )
    assert sub, "no StringEquals condition on accounts.google.com:sub"


def test_trust_pins_the_audience_with_string_equals():
    t = trust()
    # :oaud is the audience the broker asked for: a token minted for any other service is refused
    aud = re.search(
        r'condition\s*\{[^}]*test\s*=\s*"StringEquals"[^}]*variable\s*=\s*"accounts\.google\.com:oaud"'
        r"[^}]*values\s*=\s*\[var\.federation_audience\]",
        t,
        flags=re.DOTALL,
    )
    assert aud, "no StringEquals condition on accounts.google.com:oaud"


def test_trust_pins_azp_to_the_same_ids_as_defense_in_depth():
    aud = re.search(
        r'condition\s*\{[^}]*test\s*=\s*"StringEquals"[^}]*variable\s*=\s*"accounts\.google\.com:aud"'
        r"[^}]*values\s*=\s*var\.broker_google_sa_unique_id",
        trust(),
        flags=re.DOTALL,
    )
    assert aud, "no StringEquals condition on accounts.google.com:aud (azp)"


def test_trust_has_exactly_the_three_conditions():
    assert len(re.findall(r"\bcondition\s*\{", trust())) == 3


def test_the_unique_ids_are_not_marked_sensitive():
    # an identifier, not a credential; sensitive would hide the whole trust policy in the plan
    ids = block("variables.tf", 'variable "broker_google_sa_unique_id"')
    assert "sensitive" not in ids


def test_no_wildcard_or_stringlike_in_the_trust():
    t = trust()
    assert "StringLike" not in t and '"*"' not in t


def test_the_role_is_named_fleet_broker_and_lasts_an_hour():
    role = block("broker_role.tf", 'resource "aws_iam_role" "broker"')
    assert re.search(r'name\s*=\s*"fleet-broker"', role)
    assert re.search(r"max_session_duration\s*=\s*3600\b", role)
    assert "data.aws_iam_policy_document.broker_trust.json" in role


def test_the_permissions_are_exactly_get_and_put_on_inputs_and_results():
    p = permissions()
    stmts = statements(p)
    assert len(stmts) == 5
    pairs = set()
    for s in stmts:
        if "s3:ListBucket" in s or 'effect  = "Deny"' in s or re.search(r'effect\s*=\s*"Deny"', s):
            continue  # the bucket-level and Deny statements have their own tests
        actions = re.search(r"actions\s*=\s*\[([^\]]*)\]", s).group(1)
        resources = re.search(r"resources\s*=\s*\[([^\]]*)\]", s).group(1)
        assert re.search(r'effect\s*=\s*"Allow"', s) or "effect" not in s  # Allow is the default
        pairs.add(
            (tuple(re.findall(r'"([^"]+)"', actions)), tuple(re.findall(r'"([^"]+)"', resources)))
        )
    arn = "${module.results.arn}"
    assert pairs == {
        (
            ("s3:GetObject",),
            (
                f"{arn}/inputs/open/*",
                f"{arn}/results/open/*",
                f"{arn}/inputs/footage/*",
                f"{arn}/results/footage/*",
            ),
        ),
        (
            ("s3:PutObject",),
            (
                f"{arn}/results/open/*",
                f"{arn}/results/footage/*",
                f"{arn}/inputs/open/*",
                f"{arn}/inputs/footage/*",
            ),
        ),
    }


def _deny(sid: str) -> str:
    (stmt,) = [s for s in statements(permissions()) if f'"{sid}"' in s]
    return stmt


def _strs(text: str) -> list[str]:
    return re.findall(r'"([^"]+)"', text)


def _condition(stmt: str) -> tuple[str, str, list[str]]:
    (cond,) = re.findall(r"condition\s*\{(.*?)\n    \}", stmt, flags=re.DOTALL)
    test = re.search(r'test\s*=\s*"([^"]+)"', cond).group(1)
    variable = re.search(r'variable\s*=\s*"([^"]+)"', cond).group(1)
    values = _strs(re.search(r"values\s*=\s*\[([^\]]*)\]", cond).group(1))
    return test, variable, values


WRITE_PREFIXES = {"${module.results.arn}/inputs/*", "${module.results.arn}/results/*"}


def _check_deny(sid: str, test: str, variable: str, values: set[str]):
    stmt = _deny(sid)
    assert re.search(r'effect\s*=\s*"Deny"', stmt)
    assert re.search(r'actions\s*=\s*\["s3:PutObject"\]', stmt)
    assert set(_strs(re.search(r"resources\s*=\s*\[([^\]]*)\]", stmt).group(1))) == WRITE_PREFIXES
    got_test, got_var, got_values = _condition(stmt)
    assert (got_test, got_var, set(got_values)) == (test, variable, values)


def test_iam_denies_a_put_without_if_none_match():
    # Overwrite protection must not live only in the app: the bucket is unversioned (ADR 0069).
    _check_deny("OnlyConditionalWrites", "Null", "s3:if-none-match", {"true"})


def test_iam_denies_a_put_into_a_non_standard_storage_class():
    # Positive list, not StringNotEqualsIfExists: an absent header (the broker signs none) must stay allowed.
    _check_deny(
        "OnlyStandardStorageClass",
        "StringEquals",
        "s3:x-amz-storage-class",
        {
            "STANDARD_IA",
            "ONEZONE_IA",
            "INTELLIGENT_TIERING",
            "GLACIER",
            "GLACIER_IR",
            "DEEP_ARCHIVE",
            "REDUCED_REDUNDANCY",
            "EXPRESS_ONEZONE",
        },
    )


def test_no_statement_is_inverted_or_has_principals():
    for s in statements(permissions()):
        assert "not_actions" not in s and "not_resources" not in s and "principals" not in s


def test_the_role_signs_open_and_footage_but_never_derived():
    # Q82 kept this (cloud) role to `open`; ADR 0043 (Q167) adds `footage` so pass 1 jobs can reach the
    # maintainer's own workers. `derived` text stays out of reach, and so does any other prefix.
    p = permissions()
    assert "derived" not in p
    allowed = {"inputs/open/*", "results/open/*", "inputs/footage/*", "results/footage/*"}
    allows = "".join(s for s in statements(p) if not re.search(r'effect\s*=\s*"Deny"', s))
    found = set(re.findall(r'"\$\{module\.results\.arn\}/([^"]*)"', allows))
    assert found == allowed, found
    # ADR 0069: the admin's uploads go through broker-signed PUT URLs, so the role writes inputs/ too, for the
    # same two classes only.
    put = next(s for s in statements(p) if "s3:PutObject" in s)
    assert set(re.findall(r'"\$\{module\.results\.arn\}/([^"]*)"', put)) == allowed


def test_list_bucket_is_on_the_bucket_itself_with_no_condition():
    # An s3:prefix condition never matches HeadObject or GetObject (they carry no prefix), so a
    # missing key would stay 403 and every first upload would get 503. The bucket holds only
    # inputs/ and results/, and the role can already read those keys: listing adds only hash names.
    (stmt,) = [s for s in statements(permissions()) if "s3:ListBucket" in s]
    assert re.search(r'actions\s*=\s*\["s3:ListBucket"\]', stmt)
    assert re.search(r"resources\s*=\s*\[module\.results\.arn\]", stmt)
    assert "condition" not in stmt
    assert "s3:prefix" not in stmt


def test_there_is_no_delete_or_wildcard_action():
    p = permissions()
    for forbidden in ("DeleteObject", "s3:*", '"*"', "PutObjectAcl", "iam:"):
        assert forbidden not in p
    assert p.count("ListBucket") == 1


def test_the_policy_is_attached_to_the_role():
    pol = block("broker_role.tf", 'resource "aws_iam_role_policy" "broker"')
    assert "aws_iam_role.broker.id" in pol
    assert "data.aws_iam_policy_document.broker_permissions.json" in pol


def test_the_unique_ids_are_a_numeric_list_with_no_default_and_the_audience_has_one():
    ids = block("variables.tf", 'variable "broker_google_sa_unique_id"')
    assert re.search(r"type\s*=\s*list\(string\)", ids)
    assert "default" not in ids  # from TF_VAR_broker_google_sa_unique_id, never from a file
    assert "^[0-9]{21}$" in ids  # Google service account unique IDs are 21 digits
    assert re.search(r"length\(var\.broker_google_sa_unique_id\)\s*>\s*0", ids)
    aud = block("variables.tf", 'variable "federation_audience"')
    assert re.search(r'default\s*=\s*"fleet-aws-federation"', aud)


def test_role_arn_is_an_output():
    out = block("outputs.tf", 'output "broker_role_arn"')
    assert "aws_iam_role.broker.arn" in out


def test_role_arn_output_is_sensitive_to_keep_the_account_id_out_of_plans():
    out = block("outputs.tf", 'output "broker_role_arn"')
    assert re.search(r"sensitive\s*=\s*true", out)


def test_no_google_identifier_is_committed():
    # unique IDs are 21 digits: none may appear in the stack's files (tfvars are git-ignored)
    for path in STACK.glob("*.tf"):
        assert not re.search(r"\b[0-9]{18,}\b", path.read_text(encoding="utf-8")), path.name
