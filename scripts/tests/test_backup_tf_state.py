"""scripts/backup-tf-state.ps1 (ADR 0062): byte-exact backup and restore, refuses a folder inside any git working
tree, never writes plaintext, names files `<stack>-<UTC timestamp>.tfstate.age`. terraform and age are replaced by
stand-in executables (.cmd wrappers around a Python file), run under every PowerShell found (pwsh 7, powershell 5.1)."""

import base64
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "backup-tf-state.ps1"
SHELLS = [s for s in (shutil.which("pwsh"), shutil.which("powershell")) if s]

pytestmark = pytest.mark.skipif(
    not SHELLS or os.name != "nt", reason="needs Windows PowerShell (.cmd stand-ins)"
)

SECRET = "PLAINTEXT-MARKER-9f3a"
STATE = ('{"v": "' + SECRET + '", "name": "café ✓"}\n').encode("utf-8")

FAKE_TF = r"""
import os, sys
a = sys.argv[1:]
if os.environ.get("FAKE_TF_FAIL"):
    sys.stderr.write("boom\n"); sys.exit(1)
if os.environ.get("FAKE_TF_LOG"):
    open(os.environ["FAKE_TF_LOG"], "a").write(a[0] + "\n" + os.getcwd() + "\n")
if os.environ.get("FAKE_TF_SLOW"):
    import time
    open(os.environ["FAKE_TF_SLOW"], "w").write(str(os.getpid()))
    for _ in range(300):
        try:  # a terraform that keeps running even when nobody reads its output
            sys.stdout.buffer.write(b"x" * 65536); sys.stdout.buffer.flush()
        except OSError:
            pass
        time.sleep(0.1)
    sys.exit(0)
if a[1:] == ["state", "pull"]:
    sys.stdout.buffer.write(open(os.environ["FAKE_STATE_FILE"], "rb").read())
elif a[1] == "state" and a[2] == "push":
    open(os.environ["FAKE_PUSH_OUT"], "wb").write(open(a[3], "rb").read())
    open(os.environ["FAKE_PUSH_OUT"] + ".src", "w").write(a[3])
"""
FAKE_AGE = r"""
import base64, os, sys
a = sys.argv[1:]
out = a[a.index("-o") + 1]
if "-d" in a:
    body = open(a[-1], "rb").read().split(b":", 2)[2]
    open(out, "wb").write(base64.b64decode(body))
else:
    r = a[a.index("-r") + 1]
    if os.environ.get("FAKE_AGE_EARLY"):
        open(out, "wb").write(b"partial")
        sys.exit(1)
    data = sys.stdin.buffer.read()
    open(out, "wb").write(b"AGE:" + r.encode() + b":" + base64.b64encode(data))
    if os.environ.get("FAKE_AGE_FAIL"):
        sys.exit(1)
"""


@pytest.fixture
def tools(tmp_path):
    d = tmp_path / "tools dir"  # a space in the path on purpose
    d.mkdir()
    for name, src in (("tf", FAKE_TF), ("age", FAKE_AGE)):
        (d / f"{name}.py").write_text(src, encoding="utf-8")
        (d / f"{name}.cmd").write_text(
            f'@"{sys.executable}" "%~dp0{name}.py" %*\r\n', encoding="utf-8"
        )
    state = tmp_path / "state.json"
    state.write_bytes(STATE)
    return {"tf": d / "tf.cmd", "age": d / "age.cmd", "state": state}


@pytest.fixture(params=SHELLS, ids=lambda p: Path(p).stem)
def shell(request):
    return request.param


def run(shell, tools, tmp_path, args, pre="", post="", **env):
    temp = tmp_path / "temp"
    temp.mkdir(exist_ok=True)
    return subprocess.run(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f"{pre}& '{SCRIPT}' {args} -Terraform '{tools['tf']}' -Age '{tools['age']}'{post}; exit $LASTEXITCODE",
        ],
        capture_output=True,
        text=True,
        check=False,
        env={
            # A pwsh 7 parent's module path breaks 5.1's built-in modules (Get-FileHash).
            **{k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"},
            "TEMP": str(temp),
            "TMP": str(temp),
            "FAKE_STATE_FILE": str(tools["state"]),
            "FLEET_STATE_BACKUP_DIR": "",
            **env,
        },
    )


def backup(
    shell, tools, tmp_path, dest, stacks="'infra/aws/fleet','infra/homelab'", pre="", post="", **env
):
    return run(
        shell, tools, tmp_path, f"-OutDir '{dest}' -Stacks {stacks}", pre=pre, post=post, **env
    )


# Puts the shared console on UTF-8 for one run and puts it back, so no later test sees code page 65001. The
# "CP-BEFORE/CP-AFTER" lines let a test check that the script itself leaves the code page as it found it.
UTF8_PRE = (
    "$o=[Console]::InputEncoding; [Console]::InputEncoding=[Text.Encoding]::UTF8; "
    "Write-Output ('CP-BEFORE ' + [Console]::InputEncoding.CodePage); try { "
)
UTF8_POST = "; Write-Output ('CP-AFTER ' + [Console]::InputEncoding.CodePage) } finally { [Console]::InputEncoding=$o }"


def test_refuses_a_folder_inside_the_repo_and_creates_nothing(shell, tools, tmp_path):
    inside = ROOT / "scripts" / "zz-state-backups-test"
    proc = backup(shell, tools, tmp_path, inside)
    assert proc.returncode != 0 and "inside the repository" in proc.stderr
    assert not inside.exists()
    assert backup(shell, tools, tmp_path, ROOT).returncode != 0
    assert backup(shell, tools, tmp_path, ROOT / "scripts" / ".." / "docs").returncode != 0


def test_refuses_any_folder_git_calls_a_work_tree(shell, tools, tmp_path):
    repo = tmp_path / "other repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    dest = repo / "deep" / "backups"
    proc = backup(shell, tools, tmp_path, dest)
    assert proc.returncode != 0 and "git working tree" in proc.stderr
    assert not dest.exists()


def test_needs_a_folder(shell, tools, tmp_path):
    proc = run(shell, tools, tmp_path, "-Stacks 'infra/homelab'")
    assert proc.returncode != 0 and "OutDir" in proc.stderr


def test_the_environment_variable_names_the_folder(shell, tools, tmp_path):
    dest = tmp_path / "env-out"
    proc = run(
        shell,
        tools,
        tmp_path,
        "-Stacks 'infra/aws/fleet','infra/homelab'",
        FLEET_STATE_BACKUP_DIR=str(dest),
    )
    assert proc.returncode == 0, proc.stderr
    assert len(list(dest.glob("*.tfstate.age"))) == 2


def test_names_sizes_and_hashes(shell, tools, tmp_path):
    dest = tmp_path / "out"
    proc = backup(shell, tools, tmp_path, dest)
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


def test_an_absolute_stack_path_is_named_without_a_drive_colon(shell, tools, tmp_path):
    # Found on a real run: "C:\...\infra\gcp\fleet" named the file "C:..." and NTFS wrote it as an alternate
    # data stream of a 0-byte file called C.
    dest = tmp_path / "out"
    stack = str(tmp_path / "repo" / "infra" / "gcp" / "fleet")
    proc = backup(shell, tools, tmp_path, dest, stacks=f"'{stack}'")
    assert proc.returncode == 0, proc.stderr
    files = [p for p in dest.iterdir()]
    assert len(files) == 1 and re.fullmatch(r"gcp-fleet-\d{8}T\d{6}Z\.tfstate\.age", files[0].name)
    assert files[0].stat().st_size > 0


def test_encrypts_to_the_public_recipient_from_sops_yaml(shell, tools, tmp_path):
    dest = tmp_path / "out"
    assert backup(shell, tools, tmp_path, dest).returncode == 0
    recipient = re.search(
        r"age:\s*(age1[a-z0-9]+)", (ROOT / ".sops.yaml").read_text(encoding="utf-8")
    ).group(1)
    assert next(dest.iterdir()).read_bytes().startswith(f"AGE:{recipient}:".encode())


def test_backup_is_byte_exact(shell, tools, tmp_path):
    # Non-ASCII bytes and a trailing LF must survive terraform -> age untouched (console code pages garbled them).
    dest = tmp_path / "out"
    assert backup(shell, tools, tmp_path, dest, stacks="'infra/homelab'").returncode == 0
    body = next(dest.iterdir()).read_bytes().split(b":", 2)[2]
    assert base64.b64decode(body) == STATE


def test_backup_adds_no_byte_order_mark_under_a_utf8_console(shell, tools, tmp_path):
    # A parent that set a UTF-8 console (pwsh 7 profiles, `chcp 65001`) is inherited by the child: .NET then
    # prefixes a BOM to the redirected stdin when its StreamWriter is closed. Force that state here, so the
    # test no longer depends on which shell started pytest.
    dest = tmp_path / "out"
    proc = backup(
        shell, tools, tmp_path, dest, stacks="'infra/homelab'", pre=UTF8_PRE, post=UTF8_POST
    )
    assert proc.returncode == 0, proc.stderr
    body = next(dest.iterdir()).read_bytes().split(b":", 2)[2]
    assert base64.b64decode(body) == STATE


def test_backup_leaves_the_console_code_page_as_it_found_it(shell, tools, tmp_path):
    dest = tmp_path / "out"
    proc = backup(
        shell, tools, tmp_path, dest, stacks="'infra/homelab'", pre=UTF8_PRE, post=UTF8_POST
    )
    assert proc.returncode == 0, proc.stderr
    before = re.search(r"CP-BEFORE (\d+)", proc.stdout)
    after = re.search(r"CP-AFTER (\d+)", proc.stdout)
    assert before and after, proc.stdout
    assert before.group(1) == after.group(1) == "65001"


def test_restore_strips_a_byte_order_mark_from_an_old_backup(shell, tools, tmp_path):
    # Backups made by 5.1 under a UTF-8 console before the fix start with EF BB BF; terraform rejects that.
    bom_state = tmp_path / "bom-state.json"
    bom_state.write_bytes(b"\xef\xbb\xbf" + STATE)
    dest = tmp_path / "out"
    assert (
        backup(
            shell, {**tools, "state": bom_state}, tmp_path, dest, stacks="'infra/homelab'"
        ).returncode
        == 0
    )
    assert base64.b64decode(next(dest.iterdir()).read_bytes().split(b":", 2)[2]).startswith(
        b"\xef\xbb\xbf"
    )
    pushed = tmp_path / "pushed.json"
    proc = run(
        shell,
        tools,
        tmp_path,
        f"-Restore -File '{next(dest.iterdir())}' -Stack infra/homelab -Identity '{tmp_path / 'key.txt'}'",
        FAKE_PUSH_OUT=str(pushed),
    )
    assert proc.returncode == 0, proc.stderr
    assert pushed.read_bytes() == STATE


def test_restore_is_byte_exact_and_removes_its_temp_file(shell, tools, tmp_path):
    dest = tmp_path / "out"
    assert backup(shell, tools, tmp_path, dest, stacks="'infra/homelab'").returncode == 0
    pushed = tmp_path / "pushed.json"
    proc = run(
        shell,
        tools,
        tmp_path,
        f"-Restore -File '{next(dest.iterdir())}' -Stack infra/homelab -Identity '{tmp_path / 'key.txt'}'",
        FAKE_PUSH_OUT=str(pushed),
    )
    assert proc.returncode == 0, proc.stderr
    assert pushed.read_bytes() == STATE
    temp_file = Path(Path(str(pushed) + ".src").read_text())
    assert not temp_file.exists()
    assert temp_file.parent == tmp_path / "temp"


def test_restore_refuses_a_temp_folder_inside_a_git_work_tree(shell, tools, tmp_path):
    repo = tmp_path / "r"
    (repo / "t").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    pushed = tmp_path / "pushed.json"
    proc = run(
        shell,
        tools,
        tmp_path,
        f"-Restore -File '{tmp_path / 'x.age'}' -Stack infra/homelab -Identity k",
        FAKE_PUSH_OUT=str(pushed),
        TEMP=str(repo / "t"),
        TMP=str(repo / "t"),
    )
    assert proc.returncode != 0 and "git working tree" in proc.stderr
    assert not pushed.exists()


def test_no_plaintext_reaches_any_file(shell, tools, tmp_path):
    dest = tmp_path / "out"
    assert backup(shell, tools, tmp_path, dest).returncode == 0
    for folder in (dest, tmp_path / "temp"):
        for p in folder.rglob("*"):
            if p.is_file():
                assert SECRET.encode() not in p.read_bytes(), p


def test_a_failed_encryption_leaves_no_file(shell, tools, tmp_path):
    dest = tmp_path / "out"
    proc = backup(shell, tools, tmp_path, dest, FAKE_AGE_FAIL="1")
    assert proc.returncode != 0
    assert list(dest.glob("*")) == []


def test_a_failed_terraform_leaves_no_file(shell, tools, tmp_path):
    dest = tmp_path / "out"
    proc = backup(shell, tools, tmp_path, dest, FAKE_TF_FAIL="1")
    assert proc.returncode != 0
    assert list(dest.glob("*")) == []


def run_from(shell, tools, tmp_path, launch, work, args, **env):
    """Start the shell in `launch`, then Set-Location to `work` before calling the script."""
    temp = tmp_path / "temp"
    temp.mkdir(exist_ok=True)
    return subprocess.run(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f"Set-Location '{work}'; & '{SCRIPT}' {args} -Terraform '{tools['tf']}' -Age '{tools['age']}'; exit $LASTEXITCODE",
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=launch,
        env={
            **{k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"},
            "TEMP": str(temp),
            "TMP": str(temp),
            "FAKE_STATE_FILE": str(tools["state"]),
            "FLEET_STATE_BACKUP_DIR": "",
            **env,
        },
    )


def test_relative_paths_follow_set_location_not_the_launch_folder(shell, tools, tmp_path):
    launch, work = tmp_path / "launch", tmp_path / "work"
    (launch / "infra" / "x").mkdir(parents=True)
    (work / "infra" / "x").mkdir(parents=True)
    log = tmp_path / "tf.log"
    proc = run_from(
        shell,
        tools,
        tmp_path,
        launch,
        work,
        "-OutDir '../outside' -Stacks 'infra/x'",
        FAKE_TF_LOG=str(log),
    )
    assert proc.returncode == 0, proc.stderr
    chdir, cwd = log.read_text().splitlines()[:2]
    assert os.path.normcase(chdir) == os.path.normcase(f"-chdir={work / 'infra' / 'x'}")
    assert os.path.normcase(cwd) == os.path.normcase(str(work))
    assert len(list((tmp_path / "outside").glob("x-*.tfstate.age"))) == 1


def test_restore_resolves_relative_paths_against_set_location(shell, tools, tmp_path):
    launch, work = tmp_path / "launch", tmp_path / "work"
    launch.mkdir()
    (work / "infra" / "x").mkdir(parents=True)
    (work / "s.age").write_bytes(b"AGE:r:" + base64.b64encode(STATE))
    (work / "key.txt").write_text("k")
    log, pushed = tmp_path / "tf.log", tmp_path / "pushed"
    proc = run_from(
        shell,
        tools,
        tmp_path,
        launch,
        work,
        "-Restore -File 's.age' -Stack 'infra/x' -Identity 'key.txt'",
        FAKE_TF_LOG=str(log),
        FAKE_PUSH_OUT=str(pushed),
    )
    assert proc.returncode == 0, proc.stderr
    assert os.path.normcase(log.read_text().splitlines()[0]) == os.path.normcase(
        f"-chdir={work / 'infra' / 'x'}"
    )
    assert pushed.read_bytes() == STATE


def test_an_early_age_exit_kills_terraform_and_leaves_no_file(shell, tools, tmp_path):
    import time

    dest, pidfile = tmp_path / "out", tmp_path / "tf.pid"
    t0 = time.time()
    proc = backup(
        shell,
        tools,
        tmp_path,
        dest,
        stacks="'infra/x'",
        FAKE_AGE_EARLY="1",
        FAKE_TF_SLOW=str(pidfile),
    )
    assert proc.returncode != 0
    assert time.time() - t0 < 25
    assert list(dest.glob("*")) == []
    time.sleep(1)
    pid = pidfile.read_text().strip()
    alive = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}"], check=False, capture_output=True, text=True
    ).stdout
    assert pid not in alive.split(), "terraform stand-in still running"
