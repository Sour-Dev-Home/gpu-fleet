"""The worker release workflow's shape (Q98, ADR 0030): a tag builds a hashed wheel and nothing
else can publish. Two jobs: `build` runs repository code with read-only permissions; `release`
holds the write permissions and runs no repository or third-party code, only the artifact's
attestation and `gh`. The scripts tests have no YAML parser (stdlib + pytest), so this reads the
file as text, relying on the repo's fixed two-space layout."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / ".github/workflows/release-worker.yml").read_text(encoding="utf-8")
CODE = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("#")) + "\n"


def block(name: str, indent: int, text: str = CODE) -> str:
    """The lines under `name:` at this indent, up to the next key at the same or lower indent."""
    m = re.search(
        rf"^{' ' * indent}{name}:[^\n]*\n((?:(?:{' ' * indent} .*)?\n)*)", text, re.MULTILINE
    )
    assert m, f"no `{name}:` at indent {indent}"
    return m.group(1)


BUILD = block("build", 2, block("jobs", 0))
RELEASE = block("release", 2, block("jobs", 0))


def perms(job: str) -> dict[str, str]:
    return dict(re.findall(r"(\S+): (\S+)", block("permissions", 4, job)))


def test_runs_only_on_worker_version_tags():
    on = block("on", 0)
    assert re.fullmatch(r"\s*push:\s*tags: \[worker-v\*\]\s*", on), on


def test_default_permissions_are_read_only():
    assert block("permissions", 0).strip() == "contents: read"


def test_exactly_two_jobs_build_and_release():
    names = re.findall(r"^  (\w[\w-]*):\s*$", block("jobs", 0), re.MULTILINE)
    assert names == ["build", "release"]
    assert re.search(r"^    needs: build\s*$", RELEASE, re.MULTILINE)


def test_the_build_job_has_no_write_permission():
    assert perms(BUILD) == {"contents": "read"}
    assert "write" not in BUILD.split("steps:")[0]


def test_the_release_job_holds_the_write_permissions_and_only_those():
    assert perms(RELEASE) == {
        "contents": "write",  # create the release and attach the files
        "id-token": "write",  # the attestation is signed with the job's OIDC identity
        "attestations": "write",  # and stored with the repository
    }


def test_the_release_job_runs_no_repository_or_third_party_code():
    assert "actions/checkout" not in RELEASE
    assert not re.search(r"\b(uv|pip|pip3|python|python3|npm|make)\b", RELEASE.replace("uses:", ""))
    uses = re.findall(r"uses:\s*(\S+)", RELEASE)
    assert [u.split("@")[0] for u in uses] == [
        "actions/download-artifact",
        "actions/attest-build-provenance",
        "actions/attest-build-provenance",
    ]


def test_every_action_is_pinned_to_a_full_commit_sha():
    uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)", CODE, re.MULTILINE)
    assert len(uses) >= 5, uses
    for u in uses:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", u), f"not pinned by SHA: {u}"
    assert any(u.startswith("actions/upload-artifact@") for u in uses)


def test_checkout_has_full_history_and_does_not_keep_the_token():
    m = re.search(r"actions/checkout@\S+[^\n]*\n\s+with:\n((?:\s+\S.*\n)+)", BUILD)
    assert m, "checkout needs a with: block"
    assert "persist-credentials: false" in m.group(1)
    assert "fetch-depth: 0" in m.group(1)  # origin/main must be there for the ancestry check


def test_tag_must_match_the_pyproject_version():
    assert "worker/pyproject.toml" in BUILD
    assert "tomllib" in BUILD
    assert "worker-v" in BUILD
    assert "exit 1" in BUILD  # a mismatch fails the job before anything is built


def test_the_tagged_commit_must_be_on_main():
    assert re.search(r'git merge-base --is-ancestor "\$GITHUB_SHA" origin/main', BUILD)


def test_the_tag_reaches_scripts_only_through_env():
    for line in CODE.splitlines():
        if "${{" in line:
            assert "github.ref" not in line or line.lstrip().startswith(
                ("GITHUB_REF_NAME", "TAG")
            ), f"tag interpolated outside env: {line.strip()}"


def test_build_backend_is_hash_pinned():
    assert "--require-hashes" in BUILD
    assert "--build-constraint .github/ci/build-constraints.txt" in BUILD
    lock = (ROOT / ".github/ci/build-constraints.txt").read_text(encoding="utf-8")
    assert "hatchling==" in lock and "--hash=sha256:" in lock


def test_build_order_checks_then_tests_then_build_then_hash_then_upload():
    order = [
        "merge-base --is-ancestor",
        "pytest",
        "uv build",
        "sha256sum",
        "build_app_bundle.py",
        "actions/upload-artifact",
    ]
    positions = [BUILD.index(needle) for needle in order]
    assert positions == sorted(positions), dict(zip(order, positions, strict=True))


def test_release_job_order_download_then_attest_then_release():
    order = ["actions/download-artifact", "attest-build-provenance", "gh release create"]
    positions = [RELEASE.index(needle) for needle in order]
    assert positions == sorted(positions), dict(zip(order, positions, strict=True))


def test_release_attaches_the_wheel_and_its_sha256_file():
    create = RELEASE[RELEASE.index("gh release create") :]
    assert ".whl" in create and ".sha256" in create


def test_the_app_bundle_is_built_from_the_tag_and_attested_and_released():
    step = BUILD[
        BUILD.index("build_app_bundle.py") - 400 : BUILD.index("build_app_bundle.py") + 200
    ]
    assert "TAG: ${{ github.ref_name }}" in step and '"${TAG#worker-v}"' in step
    subjects = re.findall(
        r"attest-build-provenance@\S+[^\n]*\n\s+with:\n\s+subject-path: (\S+)", RELEASE
    )
    assert subjects == ["dist/*.whl", "dist/fleet-worker-app-*.zip"]
    create = RELEASE[RELEASE.index("gh release create") :]
    assert (
        "dist/fleet-worker-app-*.zip" in create and "dist/fleet-worker-app-*.zip.sha256" in create
    )


def test_the_windows_job_runs_the_launcher_tests_and_fails_if_skipped():
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    job = ci[ci.index("  windows-console:") : ci.index("\n  review-js:")]
    assert "scripts/tests/test_installer_update.py" in job
    assert job.count("skipped") >= 2  # both steps throw when their tests were skipped
