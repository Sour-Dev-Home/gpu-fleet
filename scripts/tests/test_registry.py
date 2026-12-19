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


def test_plan_with_an_output_change_is_refused(shell, tmp_path):
    doc = json.loads(plan_json(broker()))
    doc["output_changes"] = {"service_url": {"actions": ["update"], "before": "a", "after": "b"}}
    proc = check(shell, tmp_path, json.dumps(doc))
    assert proc.returncode != 0 and "output_changes" in proc.stderr and "service_url" in proc.stderr


def test_plan_with_only_no_op_outputs_passes(shell, tmp_path):
    doc = json.loads(plan_json(broker()))
    doc["output_changes"] = {"service_url": {"actions": ["no-op"], "before": "a", "after": "a"}}
    assert check(shell, tmp_path, json.dumps(doc)).returncode == 0


def test_plan_with_an_import_is_refused(shell, tmp_path):
    doc = json.loads(plan_json(broker()))
    imp = other("google_cloud_run_v2_job.worker[0]", ["no-op"])
    imp["change"]["importing"] = {"id": "projects/p/locations/l/jobs/fleet-job"}
    doc["resource_changes"].append(imp)
    proc = check(shell, tmp_path, json.dumps(doc))
    assert proc.returncode != 0 and "import" in proc.stderr and "worker[0]" in proc.stderr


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
$global:servedJson = $null
$global:newest = $null
function PinNow { Get-PinnedRegistryVersion -Text ([IO.File]::ReadAllText($global:tf)) }
function ServedFor($v) {
  @{ spec = @{ template = @{ spec = @{ containers = @(@{ env = @(
    @{ name = 'X'; value = '1' },
    @{ name = 'FLEET_WORKER_TOKENS'; valueFrom = @{ secretKeyRef = @{ name = 'fleet-worker-tokens'; key = "$v" } } }
  ) }) } } }; status = @{ latestReadyRevisionName = 'fleet-broker-00007'; latestCreatedRevisionName = 'fleet-broker-00007'; traffic = @(@{ latestRevision = $true; percent = 100 }) } } | ConvertTo-Json -Depth 10 -Compress
}
function With($o) { $c = $ports.Clone(); foreach ($k in $o.Keys) { $c[$k] = $o[$k] }; $c }
$global:enabledCalls = 0
$ports = @{
  CheckLocation = { }
  CheckVault = { }
  InitBackend = { }
  ServedVersion = { if ($global:servedJson) { $global:servedJson } else { ServedFor (PinNow) } }
  NewestEnabled = { if ($global:newest) { $global:newest } else { "$(PinNow)" } }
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


def served_json(version, ready="fleet-broker-00007", created="fleet-broker-00007"):
    env = [
        {"name": "X", "value": "1"},
        {
            "name": "FLEET_WORKER_TOKENS",
            "valueFrom": {"secretKeyRef": {"name": "fleet-worker-tokens", "key": str(version)}},
        },
    ]
    status = {
        "latestReadyRevisionName": ready,
        "latestCreatedRevisionName": created,
        "traffic": [{"latestRevision": True, "percent": 100}],
    }
    return json.dumps(
        {"spec": {"template": {"spec": {"containers": [{"env": env}]}}}, "status": status}
    )


def orchestrate(shell, tmp_path, call, plan=None, live=LIVE, pin=None, served=None, newest=None):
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
        + (
            f"$global:servedJson = @'\n{served if str(served).startswith('{') else served_json(served)}\n'@\n"
            if served is not None
            else ""
        )
        + (f"$global:newest = '{newest}'\n" if newest is not None else "")
        + "$err = $null\n"
        + f"try {{ $r = {call} }} catch {{ $err = $_.Exception.Message }}\n"
        + '@{ out = @($r | ForEach-Object { "$_" }); warn = @($wv | ForEach-Object { "$_" }); err = $err; calls = @($global:calls); added = $global:added; env = @($global:envAtPlan); asks = @($global:tokenAsks);'
        + " pin = [IO.File]::ReadAllText($global:tf); pinAtPlan = $global:pinAtPlan } | ConvertTo-Json -Depth 6 -Compress"
    )
    proc = pwsh(shell, script, tmp_path)
    assert proc.returncode == 0, proc.stderr
    return json.loads(
        proc.stdout.strip().splitlines()[-1]
    )  # a real plan port prints above the JSON line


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


HASH = "9a" * 32  # a token made on another machine: only its SHA-256 reaches this one


def test_add_by_hash_never_reads_the_vault(shell, tmp_path):
    # The token stays in the worker machine's own vault (ADR 0118); the desktop registers its hash.
    call = ADD.replace("-Clearance footage,open", f"-Clearance derived -Sha256 '{HASH}'")
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert got["err"] is None
    assert got["asks"] == []
    laptop = json.loads(got["added"])["tokens"][-1]
    assert laptop == {"name": "laptop", "sha256": HASH, "clearance": ["derived"]}
    assert got["calls"] == ["read:13", "add", "plan"]


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        ("-Sha256 'ABC'", "64 lower-case hex"),
        (f"-Sha256 '{HASH.upper()}'", "64 lower-case hex"),
        (f"-Sha256 '{HASH}' -Names 'laptop','tablet'", "one name"),
    ],
)
def test_add_by_hash_refusals_change_nothing(shell, tmp_path, change, fragment):
    call = ADD.replace("-Clearance footage,open", f"-Clearance derived {change}")
    if "-Names 'laptop','tablet'" in change:
        call = call.replace("-Names 'laptop' ", "")
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert fragment in (got["err"] or "")
    assert got["calls"] in ([], ["read:13"])  # refused before any write
    assert got["asks"] == []


def test_add_by_hash_of_a_registered_token_is_refused(shell, tmp_path):
    # the live fixture's `pc` entry carries the digest of 'tok-pc'; registering that hash again must fail
    pc = hashlib.sha256(b"tok-pc").hexdigest()
    call = ADD.replace("-Clearance footage,open", f"-Clearance derived -Sha256 '{pc}'")
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert "already registered" in (got["err"] or "")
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


# ---------------------------------------------------------------- the served version must equal the pin


def test_add_refuses_when_the_broker_serves_another_version_than_the_pin(shell, tmp_path):
    got = orchestrate(shell, tmp_path, ADD, pin=13, served=12)
    assert "serves registry version 12" in got["err"] and "pins 13" in got["err"]
    assert "git checkout -- scripts/tf-fleet.ps1" in got["err"]
    assert got["calls"] == []  # no read of the registry, no version added


def test_add_refuses_when_a_newer_enabled_version_exists(shell, tmp_path):
    got = orchestrate(shell, tmp_path, ADD, pin=13, newest=15)
    assert "newest enabled version is 15" in got["err"] and "pins 13" in got["err"]
    assert "gcloud secrets versions disable 15" in got["err"]
    assert got["calls"] == []


def test_the_newest_enabled_version_is_the_highest_number_not_the_last_text(shell, tmp_path):
    # gcloud lists versions in text order, where "9" comes after "15"; the highest number must win.
    got = orchestrate(shell, tmp_path, ADD, pin=13, newest="9 15 13")
    assert "newest enabled version is 15" in got["err"]
    assert got["calls"] == []


def test_older_enabled_versions_do_not_block_an_add(shell, tmp_path):
    got = orchestrate(shell, tmp_path, ADD, pin=13, newest="9 10 13")
    assert got["err"] is None


def test_served_check_applies_to_a_dry_run_and_a_remove_too(shell, tmp_path):
    dry = ADD.replace("-Yes", "-DryRun")
    assert (
        "serves registry version 12" in orchestrate(shell, tmp_path, dry, pin=13, served=12)["err"]
    )
    rm = "Invoke-RegistryChange -Action remove -Names 'colab' -TfFleetPath $global:tf -Ports $ports -Yes 3>$null 6>$null"
    assert (
        "serves registry version 12" in orchestrate(shell, tmp_path, rm, pin=13, served=12)["err"]
    )


def test_a_served_secret_ref_of_latest_is_refused(shell, tmp_path):
    got = orchestrate(shell, tmp_path, ADD, pin=13, served="latest")
    assert "latest" in got["err"] and got["calls"] == []


def test_newest_enabled_may_be_a_resource_path(shell, tmp_path):
    got = orchestrate(shell, tmp_path, ADD, pin=13, newest="projects/1/secrets/s/versions/13")
    assert got["err"] is None


# ---------------------------------------------------------------- the plan port returns only the exit code


def stub_tf_fleet(tmp_path, code):
    p = tmp_path / "stub-tf-fleet.ps1"
    p.write_text(
        f"Write-Output 'Terraform will perform the following actions:'\nWrite-Output 'Plan: 0 to add, 1 to change'\nexit {code}\n",
        encoding="utf-8",
    )
    return p


def test_plan_port_shows_terraform_output_and_returns_only_the_exit_code(shell, tmp_path):
    stub = stub_tf_fleet(tmp_path, 0)
    proc = pwsh(
        shell,
        f"$c = Invoke-TfFleetPlan -TfFleetPath '{stub}'\n'CODE=' + $c.GetType().Name + ':' + $c + ':' + @($c).Count",
        tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    assert "Plan: 0 to add, 1 to change" in proc.stdout  # reaches the host
    assert proc.stdout.strip().splitlines()[-1] == "CODE=Int32:0:1"


def test_plan_port_returns_a_failing_exit_code(shell, tmp_path):
    stub = stub_tf_fleet(tmp_path, 1)
    proc = pwsh(shell, f"$c = Invoke-TfFleetPlan -TfFleetPath '{stub}'\n'CODE=' + $c", tmp_path)
    assert proc.stdout.strip().splitlines()[-1] == "CODE=1"


def real_plan_port(tmp_path, code):
    stub = stub_tf_fleet(tmp_path, code)
    return ADD.replace(
        "-Ports $ports",
        f"-Ports (With @{{ Plan = {{ Invoke-TfFleetPlan -TfFleetPath '{stub}' }} }})",
    )


def test_real_plan_port_that_prints_and_exits_0_is_accepted(shell, tmp_path):
    got = orchestrate(shell, tmp_path, real_plan_port(tmp_path, 0), pin=13)
    assert got["err"] is None, got["err"]
    assert "removeplan" not in got["calls"]
    assert "'worker_registry_version=14'" in got["pin"]


def test_real_plan_port_that_prints_and_exits_1_is_refused(shell, tmp_path):
    got = orchestrate(shell, tmp_path, real_plan_port(tmp_path, 1), pin=13)
    assert "plan failed (exit 1)" in got["err"]
    assert "removeplan" in got["calls"] and "'worker_registry_version=13'" in got["pin"]


def test_a_plan_port_returning_more_than_an_exit_code_is_refused(shell, tmp_path):
    call = ADD.replace("-Ports $ports", "-Ports (With @{ Plan = { 'plan text'; 0 } })")
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert "exit code" in got["err"]
    assert "'worker_registry_version=13'" in got["pin"]


# ---------------------------------------------------------------- recovery steps


def test_refusal_warning_names_the_exact_next_steps(shell, tmp_path):
    bad = plan_json(broker(), other("google_cloud_run_v2_service.killswitch[0]", ["delete"]))
    call = ADD.replace("3>$null", "-WarningVariable wv 3>$null")
    got = orchestrate(shell, tmp_path, call, plan=bad, pin=13)
    warning = " ".join(got["warn"])
    assert "gcloud secrets versions disable 14 --secret=fleet-worker-tokens" in warning
    assert "gcloud secrets versions destroy 14 --secret=fleet-worker-tokens" in warning
    assert "git checkout -- scripts/tf-fleet.ps1" in warning
    assert "pin is back at 13" in warning


def test_runbook_covers_a_refused_or_killed_run():
    runbook = (ROOT / "docs" / "runbook.md").read_text(encoding="utf-8")
    assert runbook.count("If a run is refused or interrupted") >= 2  # add and revoke sections
    assert "killed" in runbook and "versions disable" in runbook


# ---------------------------------------------------------------- review round: gates added after the infra review


def served_check(shell, tmp_path, doc):
    f = tmp_path / "svc.json"
    f.write_text(doc, encoding="utf-8")
    return pwsh(shell, f"Get-ServedRegistryVersion -Json ([IO.File]::ReadAllText('{f}'))", tmp_path)


def test_a_broker_whose_latest_revision_is_not_ready_is_refused(shell, tmp_path):
    proc = served_check(
        shell, tmp_path, served_json(13, ready="fleet-broker-00006", created="fleet-broker-00007")
    )
    assert proc.returncode != 0
    assert "the broker's latest revision is not ready" in proc.stderr, proc.stderr


def test_a_service_description_without_a_status_is_refused(shell, tmp_path):
    doc = json.loads(served_json(13))
    del doc["status"]
    proc = served_check(shell, tmp_path, json.dumps(doc))
    assert proc.returncode != 0
    assert "latest revision is not ready" in proc.stderr, proc.stderr


def test_a_ready_broker_reads_its_version(shell, tmp_path):
    proc = served_check(shell, tmp_path, served_json(13))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "13"


def test_the_orchestrator_refuses_an_unready_broker_before_any_write(shell, tmp_path):
    doc = served_json(13, ready="fleet-broker-00006")
    got = orchestrate(shell, tmp_path, ADD, pin=13, served=doc)
    assert "latest revision is not ready" in got["err"] and got["calls"] == []


def toctou_call(newest_script):
    ports = f"(With @{{ AddVersion = {{ param($json) [void]$global:calls.Add('add'); '15' }}; NewestEnabled = {{ {newest_script} }} }})"
    return ADD.replace("-Ports $ports", f"-Ports {ports}")


def test_a_version_enabled_between_the_pin_and_the_new_one_is_refused(shell, tmp_path):
    # Another operator added 14 while this run added 15: building on 15 would silently drop 14's change.
    newest = "$global:enabledCalls++; if ($global:enabledCalls -eq 1) { '13' } else { '13 14 15' }"
    got = orchestrate(shell, tmp_path, toctou_call(newest), pin=13)
    assert "14" in got["err"] and "between" in got["err"]
    assert (
        "gcloud secrets versions disable 15" in got["err"]
        and "gcloud secrets versions destroy 15" in got["err"]
    )
    assert "'worker_registry_version=13'" in got["pin"]  # the pin was never moved
    assert "plan" not in got["calls"]


def test_a_gap_of_destroyed_versions_is_not_a_race(shell, tmp_path):
    # 14 was destroyed earlier: the new version is 15, and only enabled versions count.
    newest = "$global:enabledCalls++; if ($global:enabledCalls -eq 1) { '13' } else { '13 15' }"
    got = orchestrate(
        shell, tmp_path, toctou_call(newest), pin=13, plan=plan_json(broker(version_after="15"))
    )
    assert got["err"] is None
    assert "'worker_registry_version=15'" in got["pin"]


def test_a_failed_location_check_adds_nothing(shell, tmp_path):
    call = ADD.replace(
        "-Ports $ports",
        "-Ports (With @{ CheckLocation = { throw 'run it from inside the gpu-fleet repository' } })",
    )
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert "inside the gpu-fleet repository" in got["err"]
    assert got["calls"] == []  # not even a read
    assert "'worker_registry_version=13'" in got["pin"]


def test_a_locked_vault_adds_nothing_even_by_hash(shell, tmp_path):
    # 2026-12-19: an add by hash never read the vault, wrote version 14, then the plan step found the vault locked.
    # The vault (the plan reads five secrets from it) is checked before anything is read or written.
    call = ADD.replace("-Clearance footage,open", f"-Clearance derived -Sha256 '{HASH}'").replace(
        "-Ports $ports",
        "-Ports (With @{ CheckVault = { throw 'the fleet vault is locked' } })",
    )
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert "vault is locked" in got["err"]
    assert got["calls"] == []
    assert "'worker_registry_version=13'" in got["pin"]


def test_a_backend_that_cannot_init_adds_nothing(shell, tmp_path):
    # 2026-12-19: a fresh worktree (no .terraform) wrote version 15, then the plan needed `terraform init`; an expired
    # AWS login fails the same way. Init runs before the write, so either stops the run with nothing written.
    call = ADD.replace(
        "-Ports $ports",
        "-Ports (With @{ InitBackend = { throw 'terraform init failed (exit 1)' } })",
    )
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert "terraform init failed" in got["err"]
    assert got["calls"] == ["read:13"]  # read only: no add, no plan
    assert "'worker_registry_version=13'" in got["pin"]


def test_dry_run_needs_no_backend(shell, tmp_path):
    call = ADD.replace("-Yes", "-DryRun").replace(
        "-Ports $ports", "-Ports (With @{ InitBackend = { throw 'init must not run' } })"
    )
    got = orchestrate(shell, tmp_path, call, pin=13)
    assert got["err"] is None


def test_registry_script_inits_the_backend():
    text = (ROOT / "scripts" / "registry.ps1").read_text(encoding="utf-8")
    assert "InitBackend" in text and "init -input=false" in text


def test_registry_script_checks_the_vault_port():
    text = (ROOT / "scripts" / "registry.ps1").read_text(encoding="utf-8")
    assert "CheckVault" in text and "Assert-VaultOpen" in text


def test_repo_location_check(shell, tmp_path):
    repo = tmp_path / "repo"
    (repo / "infra" / "gcp" / "fleet").mkdir(parents=True)
    (repo / "infra" / "gcp" / "fleet" / "main.tf").write_text("", encoding="utf-8")
    inside = repo / "scripts"
    inside.mkdir()
    proc = pwsh(shell, f"Assert-RepoLocation -Repo '{repo}' -Here '{inside}'", tmp_path)
    assert proc.returncode == 0, proc.stderr
    proc = pwsh(shell, f"Assert-RepoLocation -Repo '{repo}' -Here '{tmp_path}'", tmp_path)
    assert proc.returncode != 0 and "inside the gpu-fleet repository" in proc.stderr
    proc = pwsh(
        shell,
        f"Assert-RepoLocation -Repo '{tmp_path / 'nowhere'}' -Here '{tmp_path / 'nowhere'}'",
        tmp_path,
    )
    assert proc.returncode != 0 and "inside the gpu-fleet repository" in proc.stderr


def test_registry_script_checks_the_location_port():
    text = (ROOT / "scripts" / "registry.ps1").read_text(encoding="utf-8")
    assert "CheckLocation" in text and "Assert-RepoLocation" in text


def read_action(action, **extra):
    return {
        "address": "data.google_x.y",
        "change": {"actions": [action], "before": {}, "after": {}, "after_unknown": {}},
        **extra,
    }


def test_a_read_that_is_deferred_by_a_dependency_is_refused(shell, tmp_path):
    changes = [broker(), read_action("read", action_reason="read_because_config_unknown")]
    proc = check(shell, tmp_path, plan_json(*changes))
    assert proc.returncode != 0
    assert "data.google_x.y" in proc.stderr and "action_reason" in proc.stderr, proc.stderr


def test_a_plain_read_is_allowed(shell, tmp_path):
    proc = check(shell, tmp_path, plan_json(broker(), read_action("read")))
    assert proc.returncode == 0, proc.stderr


def test_a_moved_resource_is_refused(shell, tmp_path):
    moved = other("google_cloud_run_v2_service.killswitch[0]", ["no-op"])
    moved["previous_address"] = "google_cloud_run_v2_service.old"
    proc = check(shell, tmp_path, plan_json(broker(), moved))
    assert proc.returncode != 0
    assert "previous_address" in proc.stderr or "moved" in proc.stderr, proc.stderr


STUBS = """
function Get-SecretInfo { param($Vault, $Name, $ErrorAction) __INFO__ }
function Get-Secret { param($Vault, $Name, [switch]$AsPlainText, $ErrorAction) __GET__ }
"""


def vault(shell, tmp_path, info, get="'tok'"):
    stubs = STUBS.replace("__INFO__", info).replace("__GET__", get)
    return pwsh(
        shell,
        stubs + "$v = Read-VaultToken -Name 'X'\nif ($null -eq $v) { 'NULL' } else { $v }",
        tmp_path,
    )


def test_a_locked_vault_is_not_reported_as_a_missing_token(shell, tmp_path):
    proc = vault(shell, tmp_path, "throw 'Vault is locked'")
    assert proc.returncode != 0
    assert "the fleet vault is locked or unavailable" in proc.stderr, proc.stderr


def test_a_token_not_in_the_vault_reads_as_null(shell, tmp_path):
    proc = vault(shell, tmp_path, "return @()")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "NULL"


def test_a_token_in_the_vault_is_returned(shell, tmp_path):
    proc = vault(shell, tmp_path, "return [pscustomobject]@{ Name = $Name }")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "tok"


def test_a_vault_that_fails_on_read_is_reported_as_unavailable(shell, tmp_path):
    proc = vault(shell, tmp_path, "return [pscustomobject]@{ Name = $Name }", get="throw 'boom'")
    assert proc.returncode != 0
    assert "the fleet vault is locked or unavailable" in proc.stderr, proc.stderr


def test_registry_script_no_longer_silences_the_vault_read():
    text = (ROOT / "scripts" / "registry.ps1").read_text(encoding="utf-8")
    assert "SilentlyContinue -ErrorAction" not in text and "Get-Secret" not in text
    assert "Read-VaultToken" in text


def test_docs_cover_the_review_changes():
    runbook = (ROOT / "docs" / "runbook.md").read_text(encoding="utf-8")
    assert "deletion_protection" in runbook and "BEFORE the first" in runbook  # item 4
    assert "-target=google_cloud_run_v2_service.broker[0]" in runbook  # item 10
    readme = (ROOT / "infra" / "gcp" / "fleet" / "README.md").read_text(encoding="utf-8")
    teardown = readme[readme.index("## 10. Teardown") :]
    assert "fleet-job" in teardown and "four levels" in teardown  # item 3
    jr = readme[readme.index("**GPU later:**") :][:900]
    assert "deletion_protection" in jr and "replaces the job" in jr


# ---------------------------------------------------------------- second infra review round


def check_nested_read(**extra):
    return {
        "address": "data.google_cloud_run_v2_service_iam_policy.broker",
        "mode": "data",
        "type": "google_cloud_run_v2_service_iam_policy",
        "name": "broker",
        "change": {
            "actions": ["read"],
            "before": {},
            "after": {"etag": "x"},
            "after_unknown": {"policy_data": True},
        },
        "action_reason": "read_because_check_nested",
        **extra,
    }


def test_a_check_nested_data_read_with_the_broker_change_passes(shell, tmp_path):
    proc = check(shell, tmp_path, plan_json(broker(), check_nested_read()))
    assert proc.returncode == 0, proc.stderr


def test_a_data_read_with_another_reason_is_still_refused(shell, tmp_path):
    bad = check_nested_read(action_reason="read_because_dependency_pending")
    proc = check(shell, tmp_path, plan_json(broker(), bad))
    assert proc.returncode != 0
    assert "action_reason" in proc.stderr, proc.stderr


def test_a_failing_recheck_after_the_add_names_the_cleanup_and_restores_the_pin(shell, tmp_path):
    newest = "$global:enabledCalls++; if ($global:enabledCalls -eq 1) { '13' } else { throw 'gcloud timed out' }"
    call = toctou_call(newest).replace("3>$null", "-WarningVariable wv 3>$null")
    got = orchestrate(shell, tmp_path, call, pin=13)
    warning = " ".join(got["warn"]) + " " + (got["err"] or "")
    assert "gcloud timed out" in warning
    assert "gcloud secrets versions disable 15" in warning
    assert "gcloud secrets versions destroy 15" in warning
    assert "never 13" in warning or "never version 13" in warning
    assert "'worker_registry_version=13'" in got["pin"]
    assert "plan" not in got["calls"]


def served_with_traffic(traffic):
    doc = json.loads(served_json(13))
    doc["status"]["traffic"] = traffic
    return json.dumps(doc)


def test_traffic_pinned_to_an_older_revision_is_refused(shell, tmp_path):
    old = [
        {
            "type": "TRAFFIC_TARGET_ALLOCATION_TYPE_REVISION",
            "revision": "fleet-broker-00006",
            "percent": 100,
        }
    ]
    proc = served_check(shell, tmp_path, served_with_traffic(old))
    assert proc.returncode != 0
    assert "traffic" in proc.stderr, proc.stderr


def test_traffic_split_is_refused(shell, tmp_path):
    split = [
        {"latestRevision": True, "percent": 50},
        {"revision": "fleet-broker-00006", "percent": 50},
    ]
    proc = served_check(shell, tmp_path, served_with_traffic(split))
    assert proc.returncode != 0 and "traffic" in proc.stderr, proc.stderr


@pytest.mark.parametrize(
    "traffic",
    [
        [{"latestRevision": True, "percent": 100}],
        [{"revision": "fleet-broker-00007", "percent": 100}],
    ],
)
def test_traffic_on_the_latest_revision_is_accepted(shell, tmp_path, traffic):
    proc = served_check(shell, tmp_path, served_with_traffic(traffic))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "13"


def test_runbook_says_the_destroy_advice_does_not_apply_to_the_urgent_revoke():
    runbook = (ROOT / "docs" / "runbook.md").read_text(encoding="utf-8")
    section = runbook.split("Urgent revoke while the kill switch", 1)[1].split(
        "- The next run refuses", 1
    )[0]
    assert "does not apply" in section and "keep N+1" in section.replace(
        "keep version N+1", "keep N+1"
    )
