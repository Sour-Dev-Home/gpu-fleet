"""ADR 0095: the steps a maintainer follows before announcing a worker release. The attestation check pins the tag,
its commit and the release workflow (an attestation from any other workflow or ref is refused), and a local rebuild
of the tag must give the release's bytes before its hash is announced."""

import json
import re
import shlex
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = ["docs/runbook.md", "infra/gcp/fleet/README.md"]
WORKFLOW_PATH = ".github/workflows/release-worker.yml"
WORKFLOW = f"Sour-Dev-Home/gpu-fleet/{WORKFLOW_PATH}"
VERIFY = re.compile(r"`(gh attestation verify fleet-worker-app-[^`]*)`")


def text(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def section(path: str, heading: str) -> str:
    body = text(path).split(f"\n{heading}\n", 1)[1]
    return body.split("\n## ", 1)[0]


def runbook_release() -> str:
    return section("docs/runbook.md", "## Releasing a worker update (ADR 0095)")


@pytest.mark.parametrize("path", DOCS)
def test_the_attestation_check_pins_the_tag_its_commit_and_the_workflow(path):
    commands = VERIFY.findall(text(path))
    assert commands, f"{path} has no gh attestation verify for the app bundle"
    for command in commands:
        words = shlex.split(command)
        assert words[:3] == ["gh", "attestation", "verify"]
        version = re.fullmatch(r"fleet-worker-app-(X\.Y\.Z|<version>)\.zip", words[3]).group(1)
        flags = dict(zip(words[4::2], words[5::2], strict=True))
        assert flags == {
            "-R": "Sour-Dev-Home/gpu-fleet",
            "--source-ref": f"refs/tags/worker-v{version}",
            "--source-digest": f"$(git rev-parse 'worker-v{version}^{{commit}}')",
            "--signer-workflow": WORKFLOW,
        }, command
    assert (ROOT / WORKFLOW_PATH).is_file()


PASTED = re.compile(r"`(gh attestation verify <[^`]*)`")


def test_the_pasted_wheel_check_pins_the_tag_its_commit_and_the_workflow():
    """A wheel pasted into the notebook skips the announcement, so its own check needs the same three pins."""
    cells = json.loads(text("notebooks/fleet-worker.ipynb"))["cells"]
    nb = "\n".join("".join(c["source"]) for c in cells)  # the cells' text, not the escaped JSON
    sources = {"docs/runbook.md": text("docs/runbook.md"), "notebooks/fleet-worker.ipynb": nb}
    for path, body in sources.items():
        commands = PASTED.findall(body)
        assert commands, f"{path} has no gh attestation verify for a pasted wheel"
        for command in commands:
            words = shlex.split(command.replace("\n", " "))
            assert words[:4] == ["gh", "attestation", "verify", "<wheel>"], command
            flags = dict(zip(words[4::2], words[5::2], strict=True))
            assert flags == {
                "-R": "Sour-Dev-Home/gpu-fleet",
                "--source-ref": "refs/tags/worker-vX.Y.Z",
                "--source-digest": "$(git rev-parse 'worker-vX.Y.Z^{commit}')",
                "--signer-workflow": WORKFLOW,
            }, (path, command)


def test_the_runbook_rebuilds_the_tag_like_the_workflow_before_announcing():
    steps = runbook_release()
    workflow = text(WORKFLOW_PATH)
    # The same build as the release workflow (hash-pinned build backend, then the bundle from that wheel), on Linux
    # from `git archive` of the tag: a Windows build or a bind mount changes the wheel's zip metadata (checked
    # 2026-12-08: the worker-v0.0.12 wheel rebuilt this way matched the release's SHA-256; the other two did not).
    assert (
        "uv build --wheel --require-hashes\n          --build-constraint .github/ci/build-constraints.txt"
        in workflow
    )
    rebuild = re.search(r"`(git archive --format=tar worker-vX\.Y\.Z \| docker run [^`]*)`", steps)
    assert rebuild, "the runbook rebuilds the tag from git archive in a Linux container"
    command = rebuild.group(1)
    assert re.search(
        r"docker run --rm -i ghcr\.io/astral-sh/uv:python3\.11-bookworm-slim@sha256:[0-9a-f]{64} ",
        command,
    )
    assert " -v " not in command, (
        "no bind mount: Windows files show up as mode 755 and change the wheel"
    )
    assert (
        "uv build -q --wheel --require-hashes --build-constraint .github/ci/build-constraints.txt "
        "--out-dir dist worker && python scripts/build_app_bundle.py --version X.Y.Z "
        "--wheel dist/fleet_worker-X.Y.Z-py3-none-any.whl --out dist && cat dist/fleet-worker-app-X.Y.Z.zip.sha256"
        in command
    )
    assert rebuild.start() < steps.index("`worker_release`"), (
        "the rebuild comes before the hash is announced"
    )


def test_the_pc_is_not_listed_as_updating_itself():
    when = runbook_release().split("**Steps.**", 1)[0]
    assert "scripts/pc-worker.ps1" in when
    assert not re.search(r"\(laptop, PC", when)


def test_the_adr_records_rulings_8_and_9_and_the_build_time_limit():
    adr = text("docs/adr/0095-worker-updates-from-a-broker-announced-release.md")
    as_built = adr.split("### As built", 1)[1].split("\n## ", 1)[0]
    trade_offs = adr.split("## Trade-offs", 1)[1].split("\n## ", 1)[0]
    assert "(Ruling 8)" in as_built and "Ollama" in as_built
    assert "(Ruling 9)" in as_built and "rollback" in as_built
    rows = [r for r in trade_offs.splitlines() if r.startswith("| ")]
    assert any("crash" in r and "rollback" in r for r in rows), "Ruling 9 in Trade-offs"
    assert any("build-time" in r for r in rows), "the build-time compromise limit in Trade-offs"
    assert "**Status:** Proposed" in adr


def test_the_spec_trust_table_states_the_build_time_limit():
    spec = text("docs/superpowers/specs/2026-12-08-worker-updates-design.md")
    row = next(r for r in spec.splitlines() if r.startswith("| GitHub release pipeline only"))
    assert "build-time" in row and "rebuild" in row
