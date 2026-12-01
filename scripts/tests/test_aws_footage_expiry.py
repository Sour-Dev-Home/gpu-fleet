"""Text checks on the footage input expiry (Q149, ADR 0039): objects under inputs/footage/ expire after 14
days, through an optional module variable, without touching the module's existing lifecycle rules. No cloud
call. Comments are stripped."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AWS = ROOT / "infra" / "aws"


def code(path: str) -> str:
    text = (AWS / path).read_text(encoding="utf-8")
    return re.sub(r"(?m)(^|\s)(#|//).*$", "", text)


def block(text: str, opener: str) -> str:
    """The brace-balanced block that starts at `opener`."""
    start = text.index(opener)
    depth, i = 0, text.index("{", start)
    for j in range(i, len(text)):
        depth += {"{": 1, "}": -1}.get(text[j], 0)
        if depth == 0:
            return text[start : j + 1]
    raise AssertionError(f"unbalanced block after {opener}")


def lifecycle() -> str:
    return block(
        code("modules/private-bucket/main.tf"), 'resource "aws_s3_bucket_lifecycle_configuration"'
    )


def test_the_module_takes_an_optional_map_of_prefix_to_days_defaulting_to_none():
    v = block(code("modules/private-bucket/variables.tf"), 'variable "expire_prefix_days"')
    assert re.search(r"type\s*=\s*map\(number\)", v)
    assert re.search(
        r"default\s*=\s*\{\}", v
    )  # a caller that does not ask gets exactly the old rules
    # a prefix is lowercase folder names ending in "/" (no leading "/", no "//", no "..", no wildcard
    # characters), and a day count is a whole number of at least 1
    assert "validation" in v and "v >= 1" in v and "floor(v)" in v
    found = re.search(r'regex\("(\^[^"]+\$)", k\)', v)
    assert found, "the prefix keys are not checked by a regex"
    pattern = re.compile(found.group(1).replace("\\\\", "\\"))
    for good in ("inputs/footage/", "a/", "a-b/c-d/e/"):
        assert pattern.fullmatch(good), good
    for bad in ("", "/", "/a/", "a", "a//b/", "a/../", "A/", "a b/", "a*/", "inputs/footage", "./"):
        assert not pattern.fullmatch(bad), bad


def test_each_prefix_becomes_one_expiration_rule_filtered_by_that_prefix():
    lc = lifecycle()
    # the dynamic "rule" block whose for_each is the variable (the versioning one is another)
    start = lc.rindex('dynamic "rule"', 0, lc.index("for_each = var.expire_prefix_days"))
    rule = block(lc[start:], 'dynamic "rule"')
    assert "for_each = var.expire_prefix_days" in rule
    assert re.search(r'status\s*=\s*"Enabled"', rule)
    assert re.search(r"filter\s*\{\s*prefix\s*=\s*rule\.key\s*\}", rule)
    assert re.search(r"expiration\s*\{\s*days\s*=\s*rule\.value\s*\}", rule)
    assert re.search(r'id\s*=\s*"expire-\$\{', rule)  # one id per prefix: ids must be unique


def test_rule_ids_cannot_collide_for_distinct_prefixes():
    # "a-b/" and "a/b/" are both valid keys; flattening "/" to "-" would give both "expire-a-b"
    # and the apply would fail. "." is outside the key regex, so mapping "/" to "." is one-to-one.
    rule = (AWS / "modules" / "private-bucket" / "main.tf").read_text(encoding="utf-8")
    assert 'replace(trim(rule.key, "/"), "/", ".")' in rule


def test_a_versioned_bucket_also_expires_the_prefixs_old_versions():
    # `expiration { days }` on a versioned bucket only adds a delete marker: the clip itself lives on as
    # a noncurrent version. The prefix rule must remove those too, a day after they stop being current.
    lc = lifecycle()
    start = lc.rindex('dynamic "rule"', 0, lc.index("for_each = var.expire_prefix_days"))
    rule = block(lc[start:], 'dynamic "rule"')
    nc = block(rule, 'dynamic "noncurrent_version_expiration"')
    assert "for_each = var.versioning ? [1] : []" in nc
    assert re.search(r"noncurrent_days\s*=\s*1\b", nc)


def test_the_comment_does_not_claim_the_whole_bucket_rule_cleans_the_prefix():
    text = (AWS / "modules/private-bucket/main.tf").read_text(encoding="utf-8")
    assert "the empty-filter rule above then removes the old version" not in text


def test_the_existing_rules_are_unchanged():
    lc = lifecycle()
    # both keep an empty filter (whole bucket) and only their own actions; the new rule adds a third
    # action type on a narrower filter, which S3 accepts (rules may overlap; different actions)
    abort = block(lc, 'id     = "abort-incomplete-uploads"')
    assert "filter {}" in lc
    assert "abort_incomplete_multipart_upload" in lc and "days_after_initiation = 7" in lc
    assert "expire-old-versions" in lc and "noncurrent_version_expiration" in lc
    assert "expired_object_delete_marker = true" in lc
    assert "var.versioning ? [1] : []" in lc
    assert abort  # found


def test_the_results_bucket_expires_footage_inputs_after_14_days_and_nothing_else():
    main = code("fleet/main.tf")
    m = block(main, 'module "results"')
    found = re.search(r"expire_prefix_days\s*=\s*\{(.*?)\}", m, re.DOTALL)
    assert found, "the results bucket sets no expiry"
    assert re.findall(r'"([^"]+)"\s*=\s*(\d+)', found.group(1)) == [("inputs/footage/", "14")]


def test_the_expired_prefix_is_the_footage_input_key_prefix():
    # broker/src/fleet_broker/s3.py: input_key(data_class, sha256) = inputs/<data class>/<sha256>
    s3 = (ROOT / "broker" / "src" / "fleet_broker" / "s3.py").read_text(encoding="utf-8")
    assert 'return f"inputs/{_checked(data_class)}/{sha256}"' in s3
    assert "inputs/footage/" in code("fleet/main.tf")


def test_derived_and_open_inputs_and_all_results_are_kept():
    # content-addressed results are the cache that makes a rerun free (ADR 0007): never expired here
    text = code("fleet/main.tf") + code("modules/private-bucket/main.tf")
    assert "inputs/derived/" not in text and "inputs/open/" not in text
    expiry = re.search(r"expire_prefix_days\s*=\s*\{(.*?)\}", code("fleet/main.tf"), re.DOTALL)
    assert "results" not in expiry.group(1)
