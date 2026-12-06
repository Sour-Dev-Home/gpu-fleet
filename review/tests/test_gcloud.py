"""Reading the admin token from Secret Manager (ADR 0069, spec section 6): the command, the panel's failure
sentences, and a planted marker that leaves read_admin_token only as its return value."""

import subprocess

import pytest
from fleet_review.gcloud import ACCESS, INSTALL, LOGIN, SECRET, TokenError, read_admin_token

MARKER = "PLANTED-TOKEN-0123456789abcdefghijklmnop"
EXE = "gcloud-invented-path"


def fake_run(returncode=0, stdout="", stderr="", calls=None):
    def run(argv, **kw):
        if calls is not None:
            calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, returncode, stdout, stderr)

    return run


def read(project=None, **kw):
    return read_admin_token(project, which=lambda name: EXE, **kw)


def failure(**kw) -> str:
    with pytest.raises(TokenError) as e:
        read(**kw)
    return str(e.value)


def test_the_command_reads_the_latest_version_of_the_secret():
    calls = []
    assert read(run=fake_run(stdout=MARKER + "\n", calls=calls)) == MARKER
    argv, kw = calls[0]
    assert argv == [EXE, "secrets", "versions", "access", "latest", f"--secret={SECRET}"]
    assert kw["timeout"] == 60 and kw["capture_output"] is True


def test_a_configured_project_is_passed():
    calls = []
    read("invented-project", run=fake_run(stdout=MARKER, calls=calls))
    assert calls[0][0][-1] == "--project=invented-project"


def test_no_gcloud_on_the_path():
    def never(*a, **k):
        raise AssertionError("gcloud was run")

    with pytest.raises(TokenError) as e:
        read_admin_token(None, which=lambda name: None, run=never)
    assert str(e.value) == INSTALL


def test_gcloud_vanishing_between_lookup_and_run():
    def gone(*a, **k):
        raise FileNotFoundError(2, "invented")

    assert failure(run=gone) == INSTALL


@pytest.mark.parametrize(
    "stderr",
    [
        (
            "ERROR: (gcloud.secrets.versions.access) There was a problem refreshing your current auth "
            "tokens: Reauthentication failed. cannot prompt during non-interactive execution.\n"
            "Please run:\n\n  $ gcloud auth login\n"
        ),
        (
            "ERROR: (gcloud.secrets.versions.access) You do not currently have an active account "
            "selected.\nPlease run:\n\n  $ gcloud auth login\n"
        ),
    ],
)
def test_an_expired_or_missing_login(stderr):
    assert failure(run=fake_run(1, stderr=stderr)) == LOGIN


def test_permission_denied_names_the_role_and_not_the_account():
    stderr = (
        "ERROR: (gcloud.secrets.versions.access) PERMISSION_DENIED: Permission "
        "'secretmanager.versions.access' denied for resource 'projects/invented-project/secrets/"
        "fleet-admin-token/versions/latest' (or it may not exist). This command is authenticated as "
        "invented-user@example.invalid\n"
    )
    message = failure(run=fake_run(1, stderr=stderr))
    assert message == ACCESS and "invented-user" not in message


def test_any_other_failure_names_the_exit_code_only():
    message = failure(run=fake_run(2, stderr=f"boom {MARKER}"))
    assert message == "gcloud could not read fleet-admin-token (exit 2)"


def test_a_timeout_says_so():
    def slow(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    assert "did not answer" in failure(run=slow)


@pytest.mark.parametrize("stdout", ["", "\n", "two words", "tab\tinside"])
def test_an_empty_or_odd_value_is_refused_without_echoing_it(stdout):
    message = failure(run=fake_run(stdout=stdout))
    assert "empty or has spaces" in message and "words" not in message


def test_a_warning_on_stderr_does_not_matter():
    warning = "WARNING: Python 3.9 is no longer supported by the Google Cloud CLI\n"
    assert read(run=fake_run(stdout=MARKER + "\n", stderr=warning)) == MARKER


def test_the_marker_leaves_only_as_the_return_value(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert read(run=fake_run(stdout=MARKER)) == MARKER
    message = failure(run=fake_run(1, stderr=f"PERMISSION_DENIED {MARKER}"))
    out = capsys.readouterr()
    assert MARKER not in out.out and MARKER not in out.err and MARKER not in message
    assert not list(tmp_path.iterdir())
