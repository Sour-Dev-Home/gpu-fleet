# FleetInstaller.psm1: the logic of the contributor installer (ADR 0044; spec
# docs/superpowers/specs/2026-12-01-contributor-installer-design.md), shared by install.ps1, start.ps1 and
# uninstall.ps1, and tested from scripts/tests with pwsh and, where it exists, Windows PowerShell 5.1.
#
# Rules for this folder (scripts/tests/test_installer_checks.py checks them):
# - Windows PowerShell 5.1 is the target: every Windows 10 and 11 has it, pwsh 7 is optional. No ??, ?., ternary,
#   && or ||; no ConvertFrom-Json -AsHashtable or -Depth; no ConvertFrom-SecureString -AsPlainText; no
#   Get-FileHash (5.1 loses it when it inherits pwsh 7's PSModulePath).
# - ASCII only: 5.1 reads a .ps1 without a BOM in the ANSI code page. A check mark is [char]0x2713.
# - Match text with -cmatch / -ceq and end patterns with \z: -match and -eq ignore case, and $ also matches
#   before a trailing newline.
# - pwsh 7 parses JSON numbers as Int64 and ISO date strings as DateTime; 5.1 gives Int32 and String.

$script:NamePattern = '^[a-z0-9-]{1,32}\z'
$script:TokenPattern = '^[A-Za-z0-9_-]{43}\z'
$script:HostPattern = '^[a-z0-9]([a-z0-9.-]*[a-z0-9])?\z'
$script:BrokerUrlPattern = '^https://[a-z0-9]([a-z0-9.-]*[a-z0-9])?\z'
$script:MinVramBytes = 8GB
$script:MaxInviteChars = 4096
$script:Invariant = [System.Globalization.CultureInfo]::InvariantCulture

function New-Verdict {
    param([bool]$Ok, [string]$Message)
    [pscustomobject]@{ Ok = $Ok; Message = $Message }
}

function Format-Gigabytes {
    param([long]$Bytes)
    ([math]::Round($Bytes / 1GB, 1)).ToString('0.#', $script:Invariant)
}

function Test-BrokerUrl {
    param([AllowNull()][object]$Url)
    return (($Url -is [string]) -and ($Url -cmatch $script:BrokerUrlPattern))
}

function Test-Invite {
    <# The invite's text against the installer's own broker URL (spec section 2). On any failure, Name and Token
       are $null: nothing from a refused invite is kept. #>
    param(
        [Parameter(Mandatory)][AllowEmptyString()][string]$Text,
        [Parameter(Mandatory)][string]$BrokerUrl
    )
    $refuse = {
        param([string]$Why)
        [pscustomobject]@{ Ok = $false; Message = $Why; Name = $null; Token = $null }
    }
    $again = ' Ask the maintainer for a new invite.'
    if ($Text.Length -gt $script:MaxInviteChars) { return & $refuse ('This file is too large to be an invite.' + $again) }
    try { $o = $Text | ConvertFrom-Json -ErrorAction Stop } catch { $o = $null }
    if ($null -eq $o -or $o -isnot [System.Management.Automation.PSCustomObject]) {
        return & $refuse ('This invite file is damaged.' + $again)
    }
    $keys = @($o.PSObject.Properties | ForEach-Object { $_.Name })
    $missing = @('v', 'broker_url', 'name', 'token' | Where-Object { $keys -cnotcontains $_ })
    if ($keys.Count -ne 4 -or $missing.Count -ne 0) { return & $refuse ('This invite file has unexpected contents.' + $again) }
    $v = $o.v
    if (-not (($v -is [int] -or $v -is [long]) -and $v -eq 1)) {
        return & $refuse 'This invite is for another version of the installer. Ask the maintainer for the current installer.'
    }
    if (-not (($o.broker_url -is [string]) -and ($o.broker_url -ceq $BrokerUrl))) {
        return & $refuse 'This invite was not made for this installer (it names a different fleet). Ask the maintainer.'
    }
    if (-not (($o.name -is [string]) -and ($o.name -cmatch $script:NamePattern))) { return & $refuse ('This invite has an invalid name.' + $again) }
    if (-not (($o.token -is [string]) -and ($o.token -cmatch $script:TokenPattern))) { return & $refuse ('This invite has an invalid token.' + $again) }
    [pscustomobject]@{ Ok = $true; Message = "Invite for '$($o.name)' accepted."; Name = $o.name; Token = $o.token }
}

function Get-GpuVendor {
    param([AllowEmptyString()][string]$Name, [AllowEmptyString()][string]$Compatibility)
    $text = "$Compatibility $Name"
    if ($text -cmatch 'NVIDIA') { return 'nvidia' }
    if ($text -cmatch 'Advanced Micro Devices|\bAMD\b|Radeon') { return 'amd' }
    return $null
}

function Get-GpuVerdict {
    <# The GPU the fleet can use, from adapters shaped like Get-GpuInventory's output: NVIDIA or AMD with at least
       8 GB of memory (spec section 1). With several, the biggest wins. #>
    param([Parameter(Mandatory)][AllowEmptyCollection()][object[]]$Adapters)
    $usable = @()
    foreach ($a in $Adapters) {
        if ($null -eq $a) { continue }
        $vendor = Get-GpuVendor -Name ([string]$a.Name) -Compatibility ([string]$a.AdapterCompatibility)
        if ($null -eq $vendor) { continue }
        $usable += [pscustomobject]@{ Name = [string]$a.Name; Vendor = $vendor; VramBytes = (ConvertTo-ByteCount $a.VramBytes) }
    }
    $none = [pscustomobject]@{ Ok = $false; Message = ''; Vendor = $null; Name = $null; VramBytes = [long]0 }
    if ($usable.Count -eq 0) {
        $none.Message = 'No NVIDIA or AMD graphics card was found; the fleet needs one with at least 8 GB of memory. Nothing was downloaded.'
        return $none
    }
    $best = $usable | Sort-Object -Property VramBytes -Descending | Select-Object -First 1
    if ($best.VramBytes -lt $script:MinVramBytes) {
        $none.Message = "Your $($best.Name) has $(Format-Gigabytes $best.VramBytes) GB of graphics memory; the fleet needs at least 8 GB. Nothing was downloaded."
        return $none
    }
    [pscustomobject]@{
        Ok = $true; Vendor = $best.Vendor; Name = $best.Name; VramBytes = $best.VramBytes
        Message = "Found $($best.Name) with $(Format-Gigabytes $best.VramBytes) GB."
    }
}

function ConvertTo-ByteCount {
    # A memory size from WMI or the display driver's registry key: a number, an 8-byte QWORD as bytes, or 4 bytes.
    param([AllowNull()][object]$Value)
    if ($null -eq $Value) { return [long]0 }
    if ($Value -is [byte[]]) {
        if ($Value.Length -ge 8) { return [BitConverter]::ToInt64($Value, 0) }
        if ($Value.Length -ge 4) { return [long][BitConverter]::ToUInt32($Value, 0) }
        return [long]0
    }
    try { return [long]$Value } catch { return [long]0 }
}

function Test-FreeDisk {
    param([Parameter(Mandatory)][long]$FreeBytes, [Parameter(Mandatory)][long]$NeededBytes)
    if ($FreeBytes -ge $NeededBytes) { return New-Verdict $true 'Enough free disk space.' }
    New-Verdict $false ("This needs $(Format-Gigabytes $NeededBytes) GB free on the drive with your user profile; " +
        "it has $(Format-Gigabytes $FreeBytes) GB. Nothing was downloaded.")
}

function Test-FileHash {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Sha256)
    if ($Sha256 -cnotmatch '^[0-9a-f]{64}\z') { throw "Not a lower-case SHA-256: $Sha256" }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = [System.IO.File]::OpenRead($Path)
    try { $bytes = $sha.ComputeHash($stream) } finally { $stream.Dispose(); $sha.Dispose() }
    $got = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    return ($got -ceq $Sha256)
}

$script:CurlDownload = {
    param([string]$Url, [string]$OutFile)
    # curl.exe ships with Windows 10 1803 and later. --continue-at - resumes the .part file after a dropped
    # connection; --fail turns an HTTP error into an exit status.
    & curl.exe --fail --location --retry 3 --continue-at - --output $OutFile $Url
    if ($LASTEXITCODE -eq 22) { Remove-Item -LiteralPath $OutFile -Force -ErrorAction SilentlyContinue }
    if ($LASTEXITCODE -ne 0) { throw "Download failed (curl exit $LASTEXITCODE): $Url" }
}

function Save-PinnedFile {
    <# Downloads $Url to $Path only if the bytes have the pinned SHA-256. A file already there with the right hash
       is kept (a re-run downloads nothing twice); anything else is deleted. #>
    param(
        [Parameter(Mandatory)][string]$Url,
        [Parameter(Mandatory)][string]$Sha256,
        [Parameter(Mandatory)][string]$Path,
        [scriptblock]$Download = $script:CurlDownload
    )
    if (Test-FileHash -Path $Path -Sha256 $Sha256) { return }
    $part = "$Path.part"
    & $Download $Url $part
    if (-not (Test-FileHash -Path $part -Sha256 $Sha256)) {
        Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
        throw "The download of $Url does not match its pinned SHA-256; it was deleted and nothing was installed from it. Try again later; if it repeats, tell the maintainer."
    }
    Move-Item -LiteralPath $part -Destination $Path -Force
}

Export-ModuleMember -Function *-*
