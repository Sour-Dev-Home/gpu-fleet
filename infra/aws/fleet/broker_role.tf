# The broker's AWS identity (ADR 0025). No access keys exist: the broker (a Google Cloud service
# account on Cloud Run) asks Google for an ID token and swaps it at STS for an hour of credentials
# (AssumeRoleWithWebIdentity). accounts.google.com is a built-in identity provider in AWS, so there is
# no aws_iam_openid_connect_provider to create.

data "aws_iam_policy_document" "broker_trust" {
  statement {
    sid     = "GoogleServiceAccountsOfTheFleet"
    effect  = "Allow"
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = ["accounts.google.com"]
    }

    # :sub is the service account's unique ID. Only these identities, not "any Google account".
    condition {
      test     = "StringEquals"
      variable = "accounts.google.com:sub"
      values   = var.broker_google_sa_unique_id
    }

    # :aud is the token's authorized party (azp), the same service account ID: defense in depth, so a
    # token must name the right account in both claims.
    condition {
      test     = "StringEquals"
      variable = "accounts.google.com:aud"
      values   = var.broker_google_sa_unique_id
    }

    # :oaud is the audience the token was requested for. A token minted for another service, even
    # by the same service account, is refused.
    condition {
      test     = "StringEquals"
      variable = "accounts.google.com:oaud"
      values   = [var.federation_audience]
    }
  }
}

resource "aws_iam_role" "broker" {
  name                 = "fleet-broker"
  description          = "The fleet broker on Cloud Run: signs presigned URLs for the results bucket."
  assume_role_policy   = data.aws_iam_policy_document.broker_trust.json
  max_session_duration = 3600
}

# Presigning is local, but a URL only works if its signer may do the operation. Nothing else: no
# delete, no ACLs. Workers write results through URLs; the admin writes inputs through URLs (ADR 0069:
# fleet-review and `fleet-enqueue --via-broker` need no AWS login). Classes: `open`, and `footage` since
# ADR 0043 (pass 1 on the maintainer's own workers; the broker's clearance and token clearances decide who
# leases a footage job). `derived` stays out.
data "aws_iam_policy_document" "broker_permissions" {
  statement {
    sid     = "ReadInputsAndResults"
    effect  = "Allow"
    actions = ["s3:GetObject"]
    resources = [
      "${module.results.arn}/inputs/open/*", "${module.results.arn}/results/open/*",
      "${module.results.arn}/inputs/footage/*", "${module.results.arn}/results/footage/*",
    ]
  }

  # With ListBucket, S3 answers 404 for a key that does not exist; without it, 403. The broker treats
  # 404 as "not stored" and 403 as a fault (storage_unavailable), so a wrong role or bucket policy is loud.
  # No s3:prefix condition: HeadObject and GetObject carry no prefix, so a condition would never match
  # them and a missing key would stay 403 (every first upload would get 503). The bucket holds only
  # inputs/ and results/ (Terraform state is a separate bucket) and this role can already read the
  # open keys, so listing adds nothing but content-hash names.
  statement {
    sid       = "ListForHonest404"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [module.results.arn]
  }

  # An input is keyed by its own SHA-256 and its URL is signed with If-None-Match (s3.py put_target), so no
  # upload can replace another input; inputs/footage/ still expires after 14 days (the bucket's lifecycle).
  statement {
    sid     = "WriteResultsAndAdminInputs"
    effect  = "Allow"
    actions = ["s3:PutObject"]
    resources = [
      "${module.results.arn}/results/open/*", "${module.results.arn}/results/footage/*",
      "${module.results.arn}/inputs/open/*", "${module.results.arn}/inputs/footage/*",
    ]
  }

  # The bucket is unversioned, so an overwrite is unrecoverable. The app signs If-None-Match: * into every
  # URL; this makes IAM refuse a PutObject without it (condition key s3:if-none-match, S3 user guide,
  # "Enforce conditional writes"). A Deny beats the Allow above. Null "true" = the header is absent.
  statement {
    sid       = "OnlyConditionalWrites"
    effect    = "Deny"
    actions   = ["s3:PutObject"]
    resources = ["${module.results.arn}/inputs/*", "${module.results.arn}/results/*"]
    condition {
      test     = "Null"
      variable = "s3:if-none-match"
      values   = ["true"]
    }
  }

  # Lifecycle rules (14-day footage expiry) and the cost model assume STANDARD. A positive list, not
  # StringNotEqualsIfExists: that is true for an absent key, which would deny the broker's own PUTs (no header).
  statement {
    sid       = "OnlyStandardStorageClass"
    effect    = "Deny"
    actions   = ["s3:PutObject"]
    resources = ["${module.results.arn}/inputs/*", "${module.results.arn}/results/*"]
    condition {
      test     = "StringEquals"
      variable = "s3:x-amz-storage-class"
      values = [
        "STANDARD_IA", "ONEZONE_IA", "INTELLIGENT_TIERING", "GLACIER", "GLACIER_IR",
        "DEEP_ARCHIVE", "REDUCED_REDUNDANCY", "EXPRESS_ONEZONE",
      ]
    }
  }
}

resource "aws_iam_role_policy" "broker" {
  name   = "results-bucket"
  role   = aws_iam_role.broker.id
  policy = data.aws_iam_policy_document.broker_permissions.json
}
