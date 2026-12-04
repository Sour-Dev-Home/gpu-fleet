"""scripts/backup-tf-state.ps1 (ADR 0062): refuses a folder inside the repo, never writes plaintext, names files
`<stack>-<UTC timestamp>.tfstate.age`. terraform and age are replaced by injected script blocks."""

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "backup-tf-state.ps1"
PWSH = shutil.which("pwsh") or shutil.which("powershell")

pytestmark = pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")

SECRET = "PLAINTEXT-MARKER-9f3a"
# Stand-ins: terraform prints state naming the stack; "age" records its recipient and base64s stdin into the file.
PULL = '{ param($s) \'{"stack": "\' + $s + \'", "v": "' + SECRET + "\"}' }"
ENCRYPT = (
    "{ param($r, $f) $t = ($input | Out-String); "
    "Set-Content -Path $f -Value ('AGE:' + $r + ':' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($t))) }"
)
FAILING_ENCRYPT = "{ param($r, $f) $null = ($input | Out-String); Set-Content -Path $f -Value 'partial'; throw 'age failed' }"


def run(
    out_dir,
    tmp_path,
    encrypt=ENCRYPT,
    stacks="'infra/aws/fleet','infra/homelab'",
    extra="",
    env_dir=None,
):
    temp = tmp_path / "temp"
    temp.mkdir(exist_ok=True)
    out = f"-OutDir '{out_dir}'" if out_dir else ""
    return subprocess.run(
        [
            PWSH,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f"& '{SCRIPT}' {out} -Stacks {stacks} -StatePull {PULL} -Encrypt {encrypt} {extra}",
        ],
        capture_output=True,
        text=True,
        check=False,
        env={
            **__import__("os").environ,
            "TEMP": str(temp),
            "TMP": str(temp),
            "TMPDIR": str(temp),
            "FLEET_STATE_BACKUP_DIR": str(env_dir) if env_dir else "",
        },
    )


def test_refuses_a_folder_inside_the_repo_and_creates_nothing(tmp_path):
    inside = ROOT / "scripts" / "zz-state-backups-test"
    proc = run(inside, tmp_path)
    assert proc.returncode != 0 and "inside the repository" in proc.stderr
    assert not inside.exists()
    assert run(ROOT, tmp_path).returncode != 0
    assert (
        run(ROOT / "scripts" / ".." / "docs", tmp_path).returncode != 0
    )  # ".." does not sneak back in


def test_needs_a_folder(tmp_path):
    proc = run(None, tmp_path)
    assert proc.returncode != 0 and "OutDir" in proc.stderr


def test_the_environment_variable_names_the_folder(tmp_path):
    dest = tmp_path / "env-out"
    proc = run(None, tmp_path, env_dir=dest)
    assert proc.returncode == 0, proc.stderr
    assert len(list(dest.glob("*.tfstate.age"))) == 2


def test_names_sizes_and_hashes(tmp_path):
    dest = tmp_path / "out"
    proc = run(dest, tmp_path)
    assert proc.returncode == 0, proc.stderr
    files = sorted(p.name for p in dest.iterdir())
    assert len(files) == 2
    assert re.fullmatch(r"aws-fleet-\d{8}T\d{6}Z\.tfstate\.age", files[0])
    assert re.fullmatch(r"homelab-\d{8}T\d{6}Z\.tfstate\.age", files[1])
    for name in files:
        data = (dest / name).read_bytes()
        line = next(entry for entry in proc.stdout.splitlines() if entry.startswith(name))
        assert f"{len(data)} bytes" in line
        assert hashlib.sha256(data).hexdigest() in line


def test_encrypts_to_the_public_recipient_from_sops_yaml(tmp_path):
    dest = tmp_path / "out"
    assert run(dest, tmp_path).returncode == 0
    recipient = re.search(
        r"age:\s*(age1[a-z0-9]+)", (ROOT / ".sops.yaml").read_text(encoding="utf-8")
    ).group(1)
    assert (next(dest.iterdir())).read_text().startswith(f"AGE:{recipient}:")


def test_no_plaintext_reaches_any_file(tmp_path):
    dest = tmp_path / "out"
    assert run(dest, tmp_path).returncode == 0
    # base64 of the marker never equals the marker; any file (the folder, the temp dir) holding it is plaintext.
    for folder in (dest, tmp_path / "temp"):
        for p in folder.rglob("*"):
            if p.is_file():
                assert SECRET.encode() not in p.read_bytes(), p
    assert not any(p.suffix == ".tfstate" or p.name.endswith(".json") for p in dest.iterdir())


def test_a_failed_encryption_leaves_no_file(tmp_path):
    dest = tmp_path / "out"
    proc = run(dest, tmp_path, encrypt=FAILING_ENCRYPT)
    assert proc.returncode != 0
    assert list(dest.glob("*")) == []
