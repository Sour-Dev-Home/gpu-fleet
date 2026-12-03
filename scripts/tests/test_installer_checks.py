"""The installer's checks before anything is downloaded (ADR 0044, spec sections 1-2): the invite, the GPU, the
disk, and hash-pinned downloads. Plus the folder's rules: ASCII, Windows PowerShell 5.1 syntax."""

import hashlib
import json
import os
import re

import pytest
from pwsh import SHELLS, WIN, ps, run_ps, shell_id

pytestmark = pytest.mark.skipif(
    not SHELLS, reason="PowerShell (pwsh or powershell) is not installed"
)
BROKER = "https://fleet-broker-abc123-uc.a.run.app"
TOKEN = "A" * 21 + "-" + "b" * 20 + "_"  # 43 URL-safe characters, a test value
GOOD = {"v": 1, "broker_url": BROKER, "name": "alex", "token": TOKEN}


@pytest.fixture(scope="module", params=SHELLS, ids=shell_id)
def shell(request):
    return request.param


def invite(**changes) -> str:
    return json.dumps({**GOOD, **changes})


INVITES = {
    "good": (json.dumps(GOOD), True),
    "good with a BOM-less trailing newline": (json.dumps(GOOD) + "\n", True),
    "v 2": (invite(v=2), False),
    "v string": (invite(v="1"), False),
    "v float": (invite(v=1.0), False),
    "v true": (invite(v=True), False),
    "other host": (invite(broker_url="https://evil.example"), False),
    "trailing slash": (invite(broker_url=BROKER + "/"), False),
    "upper-case url": (invite(broker_url=BROKER.upper()), False),
    "http": (invite(broker_url=BROKER.replace("https", "http")), False),
    "upper-case name": (invite(name="Alex"), False),
    "underscore name": (invite(name="a_b"), False),
    "empty name": (invite(name=""), False),
    "long name": (invite(name="a" * 33), False),
    "name with newline": (invite(name="alex\n"), False),
    "short token": (invite(token=TOKEN[:-1]), False),
    "long token": (invite(token=TOKEN + "x"), False),
    "token with plus": (invite(token="+" + TOKEN[1:]), False),
    # a whole token then \n: a $-anchored pattern accepts it, \z refuses it
    "token with newline": (invite(token=TOKEN + "\n"), False),
    "extra key": (json.dumps({**GOOD, "note": "x"}), False),
    "missing key": (json.dumps({k: v for k, v in GOOD.items() if k != "token"}), False),
    "upper-case key": (json.dumps({**{k: v for k, v in GOOD.items() if k != "v"}, "V": 1}), False),
    "not json": ("{", False),
    "array": ("[1]", False),
    "empty": ("", False),
    "too large": (json.dumps({**GOOD, "pad": "x" * 5000}), False),
}


@pytest.fixture(scope="module")
def invite_verdicts(shell, tmp_path_factory):
    cases = tmp_path_factory.mktemp("invites") / "cases.json"
    cases.write_text(json.dumps({k: v[0] for k, v in INVITES.items()}), encoding="utf-8")
    script = (
        "$cases = [IO.File]::ReadAllText($env:CASES) | ConvertFrom-Json; $out = [ordered]@{}; "
        "foreach ($p in $cases.PSObject.Properties) { $out[$p.Name] = Test-Invite -Text $p.Value -BrokerUrl $env:URL }; "
        "$out | ConvertTo-Json -Depth 3 -Compress"
    )
    return ps(shell, script, CASES=str(cases), URL=BROKER)


@pytest.mark.parametrize("case", INVITES, ids=list(INVITES))
def test_invite_checks(invite_verdicts, case):
    verdict, ok = invite_verdicts[case], INVITES[case][1]
    assert verdict["Ok"] is ok, verdict["Message"]
    if ok:
        assert (verdict["Name"], verdict["Token"]) == ("alex", TOKEN)
    else:
        assert verdict["Token"] is None and verdict["Name"] is None and verdict["Message"]


def test_an_invite_from_new_invite_passes(shell, tmp_path):
    from test_new_invite import run

    proc, _ = run(tmp_path, f"-Name alex -BrokerUrl {BROKER} -OutFile ./alex.fleetinvite")
    assert proc.returncode == 0, proc.stderr
    got = ps(
        shell,
        "Test-Invite -Text ([IO.File]::ReadAllText($env:INVITE)) -BrokerUrl $env:URL | ConvertTo-Json -Compress",
        INVITE=str(tmp_path / "alex.fleetinvite"),
        URL=BROKER,
    )
    assert got["Ok"] and got["Name"] == "alex"


BROKER_URLS = {
    BROKER: True,
    BROKER + "/": False,
    BROKER + "/v1": False,
    BROKER + "\n": False,
    BROKER.upper(): False,
    BROKER.replace("https", "http"): False,
    "https://": False,
    "": False,
}


def test_broker_url(shell, tmp_path):
    cases = tmp_path / "urls.json"
    cases.write_text(json.dumps(list(BROKER_URLS)), encoding="utf-8")
    got = ps(
        shell,
        "$urls = [IO.File]::ReadAllText($env:CASES) | ConvertFrom-Json; "
        "$out = @($urls | ForEach-Object { Test-BrokerUrl -Url $_ }) + @((Test-BrokerUrl -Url $null), (Test-BrokerUrl -Url 1)); "
        "ConvertTo-Json -InputObject $out -Compress",
        CASES=str(cases),
    )
    assert got == list(BROKER_URLS.values()) + [False, False]


GB = 1024**3
GPUS = {
    "nvidia beside an intel igpu": (
        [
            {
                "Name": "Intel(R) UHD Graphics 770",
                "AdapterCompatibility": "Intel Corporation",
                "VramBytes": 1 * GB,
            },
            {
                "Name": "NVIDIA GeForce RTX 3060",
                "AdapterCompatibility": "NVIDIA",
                "VramBytes": 12 * GB,
            },
        ],
        "nvidia",
    ),
    "amd": (
        [
            {
                "Name": "AMD Radeon RX 9070",
                "AdapterCompatibility": "Advanced Micro Devices, Inc.",
                "VramBytes": 16 * GB,
            }
        ],
        "amd",
    ),
    "exactly 8 GB": (
        [
            {
                "Name": "NVIDIA GeForce RTX 4060",
                "AdapterCompatibility": "NVIDIA",
                "VramBytes": 8 * GB,
            }
        ],
        "nvidia",
    ),
    # an "8 GB" card as its driver reports it: the RTX 4070 Laptop reads 8188 MiB, 4 MiB under 8 GiB
    "8 GB card reporting 8188 MiB": (
        [
            {
                "Name": "NVIDIA GeForce RTX 4070 Laptop GPU",
                "AdapterCompatibility": "NVIDIA",
                "VramBytes": 8188 * 1024**2,
            }
        ],
        "nvidia",
    ),
    "6 GB": (
        [
            {
                "Name": "NVIDIA GeForce RTX 3060 Laptop GPU",
                "AdapterCompatibility": "NVIDIA",
                "VramBytes": 6 * GB,
            }
        ],
        None,
    ),
    "4 GB": (
        [
            {
                "Name": "NVIDIA GeForce GTX 1650",
                "AdapterCompatibility": "NVIDIA",
                "VramBytes": 4 * GB,
            }
        ],
        None,
    ),
    "intel only": (
        [
            {
                "Name": "Intel(R) Arc(TM) A770",
                "AdapterCompatibility": "Intel Corporation",
                "VramBytes": 16 * GB,
            }
        ],
        None,
    ),
    "basic display": (
        [
            {
                "Name": "Microsoft Basic Display Adapter",
                "AdapterCompatibility": "(Standard display types)",
                "VramBytes": 0,
            }
        ],
        None,
    ),
    "none": ([], None),
}


@pytest.fixture(scope="module")
def gpu_verdicts(shell, tmp_path_factory):
    cases = tmp_path_factory.mktemp("gpus") / "cases.json"
    cases.write_text(json.dumps({k: v[0] for k, v in GPUS.items()}), encoding="utf-8")
    script = (
        "$cases = [IO.File]::ReadAllText($env:CASES) | ConvertFrom-Json; $out = [ordered]@{}; "
        "foreach ($p in $cases.PSObject.Properties) { $out[$p.Name] = Get-GpuVerdict -Adapters @($p.Value | Where-Object { $_ }) }; "
        "$out | ConvertTo-Json -Depth 3 -Compress"
    )
    return ps(shell, script, CASES=str(cases))


@pytest.mark.parametrize("case", GPUS, ids=list(GPUS))
def test_gpu_verdict(gpu_verdicts, case):
    verdict, vendor = gpu_verdicts[case], GPUS[case][1]
    assert verdict["Ok"] is (vendor is not None), verdict["Message"]
    if vendor:
        assert verdict["Vendor"] == vendor
    else:
        assert "Nothing was downloaded" in verdict["Message"]
    if case == "4 GB":
        assert "4 GB" in verdict["Message"] and "8 GB" in verdict["Message"]


def test_byte_counts_from_the_registry(shell):
    got = ps(
        shell,
        "@((ConvertTo-ByteCount ([long]17179869184)), (ConvertTo-ByteCount -Value ([byte[]](0,0,0,0,4,0,0,0))), "
        "(ConvertTo-ByteCount -Value ([byte[]](0,0,0,0x80))), (ConvertTo-ByteCount $null)) | ConvertTo-Json -Compress",
    )
    assert got == [16 * GB, 16 * GB, 2 * GB, 0]


def test_free_disk(shell):
    got = ps(
        shell,
        "@((Test-FreeDisk -FreeBytes 12GB -NeededBytes 12GB).Ok, (Test-FreeDisk -FreeBytes 11GB -NeededBytes 12GB).Ok) | ConvertTo-Json -Compress",
    )
    assert got == [True, False]


def test_sizes_ignore_the_locale(shell):
    # German Windows formats 11.5 as "11,5"; messages keep a decimal point (Review Focus, locale)
    got = ps(
        shell,
        "[System.Threading.Thread]::CurrentThread.CurrentCulture = [System.Globalization.CultureInfo]'de-DE'; "
        "(Test-FreeDisk -FreeBytes 11.5GB -NeededBytes 12GB).Message | ConvertTo-Json",
    )
    assert "it has 11.5 GB" in got, got


def test_file_hash(shell, tmp_path):
    f = tmp_path / "f.bin"
    f.write_bytes(b"hello")
    good = hashlib.sha256(b"hello").hexdigest()
    got = ps(
        shell,
        "@((Test-FileHash -Path $env:F -Sha256 $env:H), (Test-FileHash -Path $env:F -Sha256 ('0' * 64)), "
        "(Test-FileHash -Path ($env:F + '.missing') -Sha256 $env:H)) | ConvertTo-Json -Compress",
        F=str(f),
        H=good,
    )
    assert got == [True, False, False]
    upper = run_ps(shell, "Test-FileHash -Path $env:F -Sha256 $env:H.ToUpper()", F=str(f), H=good)
    assert upper.returncode != 0  # a malformed pin is a bug in pins.json: loud, not "mismatch"


def test_save_pinned_file_keeps_only_bytes_with_the_pinned_hash(shell, tmp_path):
    good = hashlib.sha256(b"hello").hexdigest()
    target = tmp_path / "x.zip"
    ok = run_ps(
        shell,
        "Save-PinnedFile -Url 'https://example.invalid/x' -Sha256 $env:H -Path $env:P -Download { param($u, $o) [IO.File]::WriteAllText($o, 'hello') }",
        H=good,
        P=str(target),
    )
    assert ok.returncode == 0, ok.stderr
    assert target.read_bytes() == b"hello" and not (tmp_path / "x.zip.part").exists()
    # present and right: no download at all
    again = run_ps(
        shell,
        "Save-PinnedFile -Url 'https://example.invalid/x' -Sha256 $env:H -Path $env:P -Download { throw 'downloaded again' }",
        H=good,
        P=str(target),
    )
    assert again.returncode == 0, again.stderr
    evil = tmp_path / "y.zip"
    bad = run_ps(
        shell,
        "Save-PinnedFile -Url 'https://example.invalid/y' -Sha256 $env:H -Path $env:P -Download { param($u, $o) [IO.File]::WriteAllText($o, 'evil') }",
        H=good,
        P=str(evil),
    )
    assert bad.returncode != 0 and "does not match" in bad.stderr
    assert not evil.exists() and not (tmp_path / "y.zip.part").exists()


# --- rules for every file in installer/windows (Review Focus 2) ---

INSTALLER_FILES = sorted(p for p in WIN.iterdir() if p.suffix in {".ps1", ".psm1", ".cmd", ".json"})
FORBIDDEN = {
    r"\?\?": "?? (pwsh 7 only)",
    r"\?\.": "?. (pwsh 7 only)",
    r"&&|\|\|": "&& or || (pwsh 7 only)",
    r"-AsHashtable": "ConvertFrom-Json -AsHashtable (pwsh 7 only)",
    r"ConvertFrom-Json[^\r\n]*-Depth": "ConvertFrom-Json -Depth (pwsh 7 only)",
    r"ConvertFrom-SecureString[^\r\n]*-AsPlainText": "ConvertFrom-SecureString -AsPlainText (pwsh 7 only)",
    r"Get-FileHash|Import-PowerShellDataFile": "a cmdlet 5.1 loses with a pwsh 7 PSModulePath",
    r"(?<![-\w])-match\b|(?<![-\w])-eq\b.*'[A-Za-z]": "case-insensitive match on text: use -cmatch / -ceq",
}


def test_installer_files_are_ascii():
    assert INSTALLER_FILES, "nothing in installer/windows"
    for path in INSTALLER_FILES:
        path.read_bytes().decode("ascii")  # raises with the offending position


@pytest.mark.parametrize("pattern", FORBIDDEN, ids=list(FORBIDDEN.values()))
def test_no_syntax_windows_powershell_lacks(pattern):
    for path in INSTALLER_FILES:
        if path.suffix in {".ps1", ".psm1"}:
            for n, line in enumerate(path.read_text(encoding="ascii").splitlines(), 1):
                if not line.lstrip().startswith("#"):
                    assert not re.search(pattern, line), f"{path.name}:{n}: {FORBIDDEN[pattern]}"


def test_every_script_parses(shell):
    files = [str(p) for p in INSTALLER_FILES if p.suffix in {".ps1", ".psm1"}]
    script = (
        "$bad = @(); foreach ($f in ($env:FILES -split [IO.Path]::PathSeparator)) { $t = $null; $e = $null; "
        "[void][System.Management.Automation.Language.Parser]::ParseFile($f, [ref]$t, [ref]$e); "
        "foreach ($x in $e) { $bad += ('{0}: {1}' -f $f, $x.Message) } }; ConvertTo-Json -InputObject @($bad) -Compress"
    )
    assert ps(shell, script, FILES=os.pathsep.join(files)) == []
