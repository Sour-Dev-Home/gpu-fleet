"""The worker release workflow's shape (Q98, ADR 0030): a tag builds a hashed wheel and nothing
else can publish. The scripts tests have no YAML parser (stdlib + pytest), so this reads the file
as text, relying on the repo's fixed two-space layout."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / ".github/workflows/release-worker.yml").read_text(encoding="utf-8")
CODE = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("#"))


def block(name: str, indent: int, text: str = CODE) -> str:
    """The lines under `name:` at this indent, up to the next key at the same or lower indent."""
    m = re.search(
        rf"^{' ' * indent}{name}:[^\n]*\n((?:(?:{' ' * indent} .*)?\n)*)", text, re.MULTILINE
    )
    assert m, f"no `{name}:` at indent {indent}"
    return m.group(1)


def test_runs_only_on_worker_version_tags():
    on = block("on", 0)
    assert re.fullmatch(r"\s*push:\s*tags: \[worker-v\*\]\s*", on), on


def test_default_permissions_are_read_only():
    assert block("permissions", 0).strip() == "contents: read"


def test_one_job_holds_the_write_permissions_and_only_those():
    assert len(re.findall(r"^  \w[\w-]*:\s*$", block("jobs", 0), re.MULTILINE)) == 1  # a single job
    perms = dict(re.findall(r"(\S+): (\S+)", block("permissions", 4)))
    assert perms == {
        "contents": "write",  # create the release and attach the files
        "id-token": "write",  # the attestation is signed with the job's OIDC identity
        "attestations": "write",  # and stored with the repository
    }


def test_every_action_is_pinned_to_a_full_commit_sha():
    uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)", CODE, re.MULTILINE)
    assert len(uses) >= 3, uses
    for u in uses:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", u), f"not pinned by SHA: {u}"
    assert any(u.startswith("actions/attest-build-provenance@") for u in uses)


def test_checkout_does_not_keep_the_token():
    assert re.search(r"actions/checkout@\S+.*\n\s+with:\n\s+persist-credentials: false", CODE)


def test_tag_must_match_the_pyproject_version():
    assert "worker/pyproject.toml" in CODE
    assert "tomllib" in CODE
    assert re.search(r"worker-v", CODE)
    assert "exit 1" in CODE  # a mismatch fails the job before anything is built


def test_the_tag_reaches_scripts_only_through_env():
    for line in CODE.splitlines():
        if "${{" in line:
            assert "github.ref" not in line or line.lstrip().startswith(
                ("GITHUB_REF_NAME", "TAG")
            ), f"tag interpolated outside env: {line.strip()}"


def test_order_tests_then_build_then_hash_then_attest_then_release():
    order = ["pytest", "uv build", "sha256sum", "attest-build-provenance", "gh release create"]
    positions = [CODE.index(needle) for needle in order]
    assert positions == sorted(positions), dict(zip(order, positions, strict=True))


def test_release_attaches_the_wheel_and_its_sha256_file():
    create = CODE[CODE.index("gh release create") :]
    assert ".whl" in create
    assert ".whl.sha256" in CODE or ".sha256" in create


def test_attestation_subject_is_the_wheel():
    m = re.search(r"attest-build-provenance@\S+[^\n]*\n\s+with:\n\s+subject-path: (\S+)", CODE)
    assert m and m.group(1).endswith(".whl"), m
