"""scripts/registry.ps1 and registry-lib.ps1 (ADR 0058): the logic runs under every PowerShell found (7 and 5.1) with
stand-ins for gcloud, terraform and the vault. Nothing here talks to a cloud."""

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LIB = ROOT / "scripts" / "registry-lib.ps1"
TF_FLEET = ROOT / "scripts" / "tf-fleet.ps1"
SHELLS = [s for s in (shutil.which("pwsh"), shutil.which("powershell")) if s]

pytestmark = pytest.mark.skipif(not SHELLS, reason="PowerShell is not installed")


@pytest.fixture(params=SHELLS, ids=lambda s: Path(s).stem.lower())
def shell(request):
    return request.param


def sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def entry(name, token, clearance=("open",), **extra):
    return {"name": name, "sha256": sha(token), "clearance": list(clearance), **extra}


LIVE = {
    "tokens": [
        entry("pc", "tok-pc", ("footage", "derived", "open")),
        entry("colab", "tok-colab", ("open",), max_leases=2),
        entry("viewer", "tok-viewer", ("open", "derived"), role="viewer"),
    ]
}


def pwsh(shell, script, tmp_path):
    f = tmp_path / "t.ps1"
    f.write_text(f"$ErrorActionPreference='Stop'\n. '{LIB}'\n{script}", encoding="utf-8")
    cmd = [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(f)]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def ok(shell, script, tmp_path):
    proc = pwsh(shell, script, tmp_path)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout) if proc.stdout.strip() else None


def refused(shell, script, tmp_path, fragment):
    proc = pwsh(shell, script, tmp_path)
    assert proc.returncode != 0, f"expected a refusal, got: {proc.stdout}"
    assert fragment in proc.stderr, proc.stderr


# ---------------------------------------------------------------- pin parsing and rewriting


def test_pin_is_parsed_from_the_real_wrapper(shell, tmp_path):
    expected = int(
        next(
            line
            for line in TF_FLEET.read_text().splitlines()
            if "'worker_registry_version=" in line
        )
        .split("=")[1]
        .strip("', ")
    )
    got = ok(
        shell,
        f"Get-PinnedRegistryVersion -Text ([IO.File]::ReadAllText('{TF_FLEET}')) | ConvertTo-Json",
        tmp_path,
    )
    assert got == expected


@pytest.mark.parametrize(
    "text",
    [
        "'worker_registry_version=latest'",
        "no pin here",
        "'worker_registry_version=1'\n'worker_registry_version=2'",
    ],
)
def test_unparseable_pin_is_refused(shell, tmp_path, text):
    refused(shell, f"Get-PinnedRegistryVersion -Text @'\n{text}\n'@", tmp_path, "exactly one")


def test_pin_rewrite_touches_only_that_line(shell, tmp_path):
    original = TF_FLEET.read_bytes().decode("utf-8")
    script = (
        f"$t = [IO.File]::ReadAllText('{TF_FLEET}'); "
        "Set-PinnedRegistryVersion -Text $t -Version 99 | ConvertTo-Json"
    )
    new = ok(shell, script, tmp_path)
    old_lines, new_lines = original.splitlines(keepends=True), new.splitlines(keepends=True)
    assert len(old_lines) == len(new_lines)
    changed = [(a, b) for a, b in zip(old_lines, new_lines) if a != b]
    assert len(changed) == 1
    assert changed[0][1].strip() == "'worker_registry_version=99'"
    assert changed[0][1].replace("99", "") == changed[0][0].replace(
        changed[0][0].split("=")[1].split("'")[0], ""
    )


# ---------------------------------------------------------------- merge and remove


def plan_script(action, names, tokens=None, extra="", live=LIVE):
    toks = "@{" + ";".join(f"'{k}'='{v}'" for k, v in (tokens or {}).items()) + "}"
    return (
        f"$live = ConvertFrom-RegistryJson -Json @'\n{json.dumps(live)}\n'@\n"
        f"$p = Get-RegistryPlan -Action {action} -Live $live -Names {names} -Tokens {toks} {extra}\n"
        "@{ json = (ConvertTo-RegistryJson -Entries $p.Entries); changes = @($p.Changes) } | ConvertTo-Json -Depth 8 -Compress"
    )


def test_add_appends_and_leaves_existing_entries_untouched(shell, tmp_path):
    got = ok(
        shell,
        plan_script("add", "'laptop'", {"laptop": "tok-laptop"}, "-Clearance footage,open"),
        tmp_path,
    )
    registry = json.loads(got["json"])
    assert registry["tokens"][:3] == LIVE["tokens"]  # role and max_leases untouched
    assert registry["tokens"][3] == entry("laptop", "tok-laptop", ("footage", "open"))
    assert got["changes"] == [
        {"change": "add", "name": "laptop", "clearance": "footage,open", "role": "worker"}
    ]
    assert "tok-laptop" not in json.dumps(got["changes"])


def test_add_with_role_and_max_leases(shell, tmp_path):
    got = ok(
        shell,
        plan_script("add", "'v2'", {"v2": "tok-v2"}, "-Clearance open -Role viewer -MaxLeases 1"),
        tmp_path,
    )
    assert json.loads(got["json"])["tokens"][3] == entry(
        "v2", "tok-v2", role="viewer", max_leases=1
    )


def test_add_two_names_with_one_clearance(shell, tmp_path):
    got = ok(
        shell,
        plan_script("add", "'a','b'", {"a": "tok-a", "b": "tok-b"}, "-Clearance open"),
        tmp_path,
    )
    assert [t["name"] for t in json.loads(got["json"])["tokens"]] == [
        "pc",
        "colab",
        "viewer",
        "a",
        "b",
    ]


def test_single_entry_registry_stays_a_list(shell, tmp_path):
    got = ok(
        shell,
        plan_script(
            "add", "'a'", {"a": "t"}, "-Clearance open", live={"tokens": [entry("pc", "tok-pc")]}
        ),
        tmp_path,
    )
    assert len(json.loads(got["json"])["tokens"]) == 2
    got = ok(
        shell,
        plan_script("remove", "'a'", live={"tokens": [entry("pc", "tok-pc"), entry("a", "t")]}),
        tmp_path,
    )
    assert json.loads(got["json"]) == {"tokens": [entry("pc", "tok-pc")]}


def test_remove_drops_only_the_named_entries(shell, tmp_path):
    got = ok(shell, plan_script("remove", "'colab'"), tmp_path)
    assert json.loads(got["json"])["tokens"] == [LIVE["tokens"][0], LIVE["tokens"][2]]
    assert got["changes"] == [
        {"change": "remove", "name": "colab", "clearance": "open", "role": "worker"}
    ]


@pytest.mark.parametrize(
    "script,fragment",
    [
        (
            plan_script("add", "'pc'", {"pc": "other"}, "-Clearance open"),
            "already in the live registry",
        ),
        (
            plan_script("add", "'new'", {"new": "tok-colab"}, "-Clearance open"),
            "already registered as 'colab'",
        ),
        (
            plan_script("add", "'a','b'", {"a": "same", "b": "same"}, "-Clearance open"),
            "already registered as 'a'",
        ),
        (plan_script("add", "'new'", {"new": "t"}), "-Clearance is required"),
        (plan_script("add", "'Bad'", {"Bad": "t"}, "-Clearance open"), "lower-case"),
        (plan_script("add", "'a','a'", {"a": "t"}, "-Clearance open"), "listed twice"),
        (plan_script("remove", "'ghost'"), "'ghost' is not in the live registry"),
        (plan_script("remove", "'pc','colab','viewer'"), "last entry"),
    ],
    ids=[
        "dup-name",
        "dup-hash",
        "dup-hash-in-batch",
        "no-clearance",
        "bad-name",
        "dup-in-list",
        "unknown",
        "last",
    ],
)
def test_refusals(shell, tmp_path, script, fragment):
    refused(shell, script, tmp_path, fragment)


# ---------------------------------------------------------------- plan JSON check

ENV_PATH_BASE = "template.0.containers.0.env"


def broker(version_before="13", version_after="14", extra_after=None, unknown=None):
    def env(v):
        return [
            {
                "name": "FLEET_ADMIN_TOKEN",
                "value_source": [{"secret_key_ref": [{"secret": "a", "version": "latest"}]}],
            },
            {
                "name": "FLEET_WORKER_TOKENS",
                "value_source": [{"secret_key_ref": [{"secret": "r", "version": v}]}],
            },
        ]

    def body(v):
        return {
            "name": "fleet-broker",
            "etag": "x",
            "template": [{"containers": [{"image": "img@sha256:1", "env": env(v)}]}],
        }

    after = body(version_after)
    after.update(extra_after or {})
    return {
        "address": "google_cloud_run_v2_service.broker[0]",
        "change": {
            "actions": ["update"],
            "before": body(version_before),
            "after": after,
            "after_unknown": unknown or {},
        },
    }


def other(address, actions):
    return {
        "address": address,
        "change": {"actions": actions, "before": {}, "after": {}, "after_unknown": {}},
    }


def plan_json(*changes):
    noop = other("google_cloud_run_v2_service.killswitch[0]", ["no-op"])
    return json.dumps({"resource_changes": [noop, *changes]})


def check(shell, tmp_path, plan, expected=14):
    path = tmp_path / "plan.json"
    path.write_text(plan, encoding="utf-8")
    return pwsh(
        shell,
        f"Test-RegistryOnlyPlan -PlanJson ([IO.File]::ReadAllText('{path}')) -ExpectedVersion {expected}",
        tmp_path,
    )


def test_plan_with_only_the_registry_version_passes(shell, tmp_path):
    proc = check(shell, tmp_path, plan_json(broker()))
    assert proc.returncode == 0, proc.stderr


def test_plan_ignores_computed_fields_terraform_marks_unknown(shell, tmp_path):
    plan = plan_json(broker(extra_after={"etag": None}, unknown={"etag": True}))
    assert check(shell, tmp_path, plan).returncode == 0


@pytest.mark.parametrize(
    "changes,fragment",
    [
        (
            [broker(), other("google_cloud_run_v2_service.killswitch[0]", ["delete"])],
            "killswitch[0] (delete)",
        ),
        ([other("google_cloud_run_v2_service.broker[0]", ["delete", "create"])], "does not update"),
        ([broker(), other("google_cloud_run_v2_job.fleet[0]", ["update"])], "touches more than"),
        ([broker(), other("google_secret_manager_secret.token", ["create"])], "touches more than"),
        ([broker(extra_after={"name": "other"})], "changes more than the registry version"),
        ([], "changes nothing"),
        ([broker(version_after="13")], "no visible difference"),
        ([broker(version_after="15")], "expected 14"),
    ],
    ids=[
        "destroy-other",
        "replace-broker",
        "update-other",
        "create-other",
        "extra-field",
        "empty",
        "same",
        "wrong-version",
    ],
)
def test_plan_refusals(shell, tmp_path, changes, fragment):
    proc = check(shell, tmp_path, plan_json(*changes))
    assert proc.returncode != 0
    assert fragment in proc.stderr, proc.stderr


def test_plan_touching_another_env_var_is_refused(shell, tmp_path):
    b = broker()
    b["change"]["after"]["template"][0]["containers"][0]["env"][0]["value_source"][0][
        "secret_key_ref"
    ][0]["version"] = "7"
    proc = check(shell, tmp_path, plan_json(b))
    assert proc.returncode != 0 and "FLEET_ADMIN_TOKEN" in proc.stderr


def test_plan_changing_the_image_is_refused(shell, tmp_path):
    b = broker()
    b["change"]["after"]["template"][0]["containers"][0]["image"] = "img@sha256:2"
    proc = check(shell, tmp_path, plan_json(b))
    assert proc.returncode != 0 and "containers[0].image" in proc.stderr


# ---------------------------------------------------------------- orchestration with stand-ins

PORTS = """
$global:calls = New-Object System.Collections.ArrayList
$global:added = $null
$global:envAtPlan = $null
$global:planJson = '__PLAN__'
$global:tokenAsks = New-Object System.Collections.ArrayList
function With($o) { $c = $ports.Clone(); foreach ($k in $o.Keys) { $c[$k] = $o[$k] }; $c }
$ports = @{
  ReadRegistry = { param($v) [void]$global:calls.Add("read:$v"); '__LIVE__' }
  GetToken = { param($n) [void]$global:tokenAsks.Add($n); 'tok-' + $n.Substring(19).ToLower() }
  Confirm = { param($q) [void]$global:calls.Add('confirm'); $true }
  AddVersion = { param($json) [void]$global:calls.Add('add'); $global:added = $json; '14' }
  LiveImages = { @{ broker = 'b@sha256:1'; killswitch = 'k@sha256:2'; job = 'j@sha256:3' } }
  Plan = {
    [void]$global:calls.Add('plan')
    $global:envAtPlan = @($env:TF_VAR_broker_image, $env:TF_VAR_killswitch_image, $env:TF_VAR_job_image)
    $global:pinAtPlan = [IO.File]::ReadAllText($global:tf)
    0
  }
  ShowPlan = { $global:planJson }
  RemovePlan = { [void]$global:calls.Add('removeplan') }
}
$global:tf = Join-Path $env:TEMP_DIR 'tf-fleet.ps1'
Copy-Item '__TF__' $global:tf
"""


def orchestrate(shell, tmp_path, call, plan=None, live=LIVE, pin=None):
    # The live registry the stand-in gcloud serves differs from any vault copy: the tool must use this one.
    preamble = (
        PORTS.replace("__PLAN__", plan or plan_json(broker()))
        .replace("__LIVE__", json.dumps(live))
        .replace("__TF__", str(TF_FLEET))
    )
    script = (
        f"$env:TEMP_DIR = '{tmp_path}'\n{preamble}\n"
        + (
            f"$t=[IO.File]::ReadAllText($global:tf); [IO.File]::WriteAllText($global:tf, ($t -replace \"'worker_registry_version=\\d+'\", \"'worker_registry_version={pin}'\"))\n"
            if pin
            else ""
        )
        + "$err = $null\n"
        + f"try {{ $r = {call} }} catch {{ $err = $_.Exception.Message }}\n"
        + "@{ err = $err; calls = @($global:calls); added = $global:added; env = @($global:envAtPlan); asks = @($global:tokenAsks);"
        + " pin = [IO.File]::ReadAllText($global:tf); pinAtPlan = $global:pinAtPlan } | ConvertTo-Json -Depth 6 -Compress"
    )
    return ok(shell, script, tmp_path)


ADD = "Invoke-RegistryChange -Action add -Names 'laptop' -Clearance footage,open -TfFleetPath $global:tf -Ports $ports -Yes 3>$null 6>$null"


def test_add_uses_the_live_version_not_a_vault_copy(shell, tmp_path):
    # live is at pin 13 and holds three entries; a stale vault copy would hold only `pc` (tonight's incident).
    got = orchestrate(shell, tmp_path, ADD, pin=13)
    assert got["err"] is None
    assert got["calls"][0] == "read:13"
    assert got["asks"] == ["FLEET_WORKER_TOKEN_LAPTOP"]  # never FLEET_WORKER_TOKENS
    assert [t["name"] for t in json.loads(got["added"])["tokens"]] == [
        "pc",
        "colab",
        "viewer",
        "laptop",
    ]


def test_add_pins_and_plans_with_live_images(shell, tmp_path):
    got = orchestrate(shell, tmp_path, ADD, pin=13)
    assert got["calls"] == ["read:13", "add", "plan"]  # -Yes: no confirm; never an apply
    assert got["env"] == ["b@sha256:1", "k@sha256:2", "j@sha256:3"]
    assert "'worker_registry_version=14'" in got["pinAtPlan"]
    assert "'worker_registry_version=14'" in got["pin"]
    assert "removeplan" not in got["calls"]


def test_refused_plan_deletes_tfplan_and_restores_the_pin(shell, tmp_path):
    bad = plan_json(broker(), other("google_cloud_run_v2_service.killswitch[0]", ["delete"]))
    got = orchestrate(shell, tmp_path, ADD, plan=bad, pin=13)
    assert "touches more than" in got["err"]
    assert "removeplan" in got["calls"]
    assert "'worker_registry_version=13'" in got["pin"]


def test_dry_run_changes_nothing(shell, tmp_path):
    call = ADD.replace("-Yes", "-DryRun")
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert got["err"] is None
    assert got["calls"] == ["read:13"]
    assert "'worker_registry_version=13'" in got["pin"]


def test_declined_confirmation_changes_nothing(shell, tmp_path):
    call = ADD.replace("-Yes", "").replace(
        "-Ports $ports", "-Ports (With @{ Confirm = { $false } })"
    )
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert "cancelled" in got["err"]
    assert got["calls"] == ["read:13"]


def test_missing_vault_token_is_refused_before_anything_changes(shell, tmp_path):
    call = ADD.replace("-Ports $ports", "-Ports (With @{ GetToken = { $null } })")
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert "new-worker-token.ps1" in got["err"]
    assert got["calls"] == ["read:13"]


def test_remove_refuses_unknown_name_before_any_write(shell, tmp_path):
    call = "Invoke-RegistryChange -Action remove -Names 'ghost' -TfFleetPath $global:tf -Ports $ports -Yes 3>$null 6>$null"
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert "not in the live registry" in got["err"]
    assert got["calls"] == ["read:13"]


def test_remove_plans(shell, tmp_path):
    call = "Invoke-RegistryChange -Action remove -Names 'colab' -TfFleetPath $global:tf -Ports $ports -Yes 3>$null 6>$null"
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert got["err"] is None
    assert [t["name"] for t in json.loads(got["added"])["tokens"]] == ["pc", "viewer"]
    assert got["asks"] == []  # removing needs no token


def test_missing_live_image_is_refused_before_planning(shell, tmp_path):
    call = ADD.replace(
        "-Ports $ports",
        "-Ports (With @{ LiveImages = { @{ broker = 'b'; killswitch = ''; job = 'j' } } })",
    )
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert "killswitch image" in got["err"]
    assert got["calls"] == ["read:13"]  # no version added either
