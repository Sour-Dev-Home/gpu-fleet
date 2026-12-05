"""Does S3 enforce what the broker signs into a presigned PUT? (ADR 0025, Q76)

The broker signs the upload's length, its SHA-256 and "If-None-Match: *" into the URL. Whether S3
HONOURS each of those on a presigned PUT is not documented clearly, so measure it, against the real
bucket, with your own login (no keys are stored anywhere). From the repo root:

    aws login --profile fleet
    $env:AWS_PROFILE = "fleet"; $env:AWS_REGION = "us-east-1"
    uv run --directory broker python ../scripts/probe-presign.py --bucket <results bucket>

(the bucket name is `terraform output results_bucket` in infra/aws/fleet). The bucket policy lets only the
broker role and the admin role (`admin_principal_arn`, Q94) touch objects, so the login above must be that admin
role: from any other principal the control upload gets 403 and the probe exits 2. It uses the broker's
own signing code, writes only under results/probe/<random>/ and deletes everything it wrote.
After `terraform apply` the maintainer runs it with `aws login --profile fleet`: the bucket policy's refusals of an
unconditional PUT and of a GLACIER PUT (ADR 0069) cover every principal, so that login is checked too.

Prints one line per question and exits 0 if all are enforced, 1 if any is not, 2 if the
control upload failed (the probe itself is broken: fix that first, the other answers mean nothing).
What "not enforced" means for the system: nothing breaks, because /complete HEADs the stored
object and compares its size and SHA-256 with what /upload-url declared (a weaker guarantee than
refusing the bytes at upload: a bad object is stored, then refused, and ignored).
"""

import argparse
import hashlib
import os
import re
import sys
import uuid

QUESTIONS = {
    "wrong_length": "a body longer than the signed length is refused",
    "wrong_checksum": "a body whose SHA-256 differs from the signed one is refused",
    "overwrite": "a second PUT to an existing key is refused (If-None-Match: *)",
    # Bucket policy (private-bucket module, ADR 0069). It denies every principal, so the maintainer's own
    # login (`aws login --profile fleet`, run after apply) is enough to check both.
    "no_if_none_match": "a PUT without If-None-Match to a fresh key is refused (bucket policy)",
    "glacier": "a PUT with x-amz-storage-class GLACIER is refused (bucket policy)",
}


POLICY = (
    "no_if_none_match",
    "glacier",
)  # refused by the bucket policy: S3 answers 403 AccessDenied


def error_code(body: str) -> str:
    """The <Code> of an S3 XML error body, or "" if there is none."""
    m = re.search(r"<Code>([^<]*)</Code>", body)
    return m.group(1) if m else ""


def verdicts(
    statuses: dict[str, int], codes: dict[str, str] | None = None
) -> tuple[int, list[str]]:
    """(exit code, report lines) from the HTTP status (and S3 error code) each probe got. A 2xx means S3
    accepted the bytes. For the bucket-policy questions "refused" also needs the error code AccessDenied:
    any other 4xx (a broken signature, a typo in the probe) says nothing about the policy."""
    codes = codes or {}
    if not 200 <= statuses["control"] < 300:
        return 2, [
            f"CONTROL FAILED: a correct upload got HTTP {statuses['control']}; fix this first"
        ]
    lines, code = [], 0
    for name, text in QUESTIONS.items():
        status = statuses[name]
        enforced = not 200 <= status < 300
        if name in POLICY:
            enforced = enforced and codes.get(name) == "AccessDenied"
        code = code or (0 if enforced else 1)
        shown = f"HTTP {status}" + (f" {codes[name]}" if codes.get(name) else "")
        lines.append(f"{'ENFORCED    ' if enforced else 'NOT ENFORCED'}  {text} ({shown})")
    return code, lines


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--bucket", required=True)
    p.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))
    args = p.parse_args(argv)

    import boto3  # imported here: the report logic above needs nothing
    import httpx
    from fleet_broker import s3

    client = boto3.client("s3", region_name=args.region, config=s3.client_config())
    bucket = s3.ResultBucket(client, args.bucket)
    prefix = f"results/probe/{uuid.uuid4().hex}"
    body = b"probe body, 0123456789"
    keys = {name: f"{prefix}/{name}" for name in ("control", *QUESTIONS)}

    statuses: dict[str, int] = {}
    codes: dict[str, str] = {}

    def record(name: str, r) -> None:
        statuses[name] = r.status_code
        codes[name] = error_code(r.text)

    def put(name: str, data: bytes, signed_for: bytes, key: str | None = None) -> None:
        target = bucket.put_target(
            key or keys[name], hashlib.sha256(signed_for).hexdigest(), len(signed_for), expires=60
        )
        record(name, httpx.put(target.url, content=data, headers=target.headers, timeout=30))

    def put_unsigned(name: str, extra: dict, headers: dict) -> None:
        """A PUT whose URL the caller signs WITHOUT If-None-Match (what a broker bug would produce)."""
        url = client.generate_presigned_url(
            "put_object", Params={"Bucket": args.bucket, "Key": keys[name], **extra}, ExpiresIn=60
        )
        record(name, httpx.put(url, content=body, headers=headers, timeout=30))

    try:
        put("control", body, body)
        put("wrong_length", body + b"!", body)
        other = b"x" * len(body)  # same length, different bytes: only the checksum can tell
        put("wrong_checksum", other, body)
        put("overwrite", body, body, key=keys["control"])  # the control key now exists
        put_unsigned("no_if_none_match", {}, {})
        put_unsigned(
            "glacier",
            {"StorageClass": "GLACIER", "IfNoneMatch": "*"},
            {"x-amz-storage-class": "GLACIER", "If-None-Match": "*"},
        )
    finally:
        for key in keys.values():
            client.delete_object(
                Bucket=args.bucket, Key=key
            )  # your login may delete; the role may not
        print(f"deleted everything under {prefix}/")
    code, lines = verdicts(statuses, codes)
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
