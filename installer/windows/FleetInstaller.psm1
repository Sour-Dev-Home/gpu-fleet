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

function Read-Pins {
    param([Parameter(Mandatory)][string]$Path)
    [System.IO.File]::ReadAllText($Path) | ConvertFrom-Json
}

function Test-ReleasePins {
    <# The fields of pins.json that are not ready for release (empty when ready). The repo's copy has
       placeholders; scripts/build-installer.ps1 fills them for one worker-v* release. #>
    param([Parameter(Mandatory)][object]$Pins)
    $notReady = @()
    if (-not (Test-BrokerUrl $Pins.broker_url)) { $notReady += 'broker_url' }
    if ([string]$Pins.results_host -cnotmatch $script:HostPattern) { $notReady += 'results_host' }
    if ([string]$Pins.version -cnotmatch '^\d+\.\d+\.\d+\z') { $notReady += 'version' }
    if ([string]$Pins.wheel.file -cnotmatch '^fleet_worker-\d+\.\d+\.\d+-py3-none-any\.whl\z') { $notReady += 'wheel.file' }
    if ([string]$Pins.wheel.sha256 -cnotmatch '^[0-9a-f]{64}\z') { $notReady += 'wheel.sha256' }
    foreach ($k in 'uv', 'ollama', 'ollama_rocm') {
        $entry = $Pins.$k
        if ($null -eq $entry -or [string]$entry.sha256 -cnotmatch '^[0-9a-f]{64}\z' -or
            [string]$entry.url -cnotmatch '^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/releases/download/') {
            $notReady += $k
        }
    }
    return $notReady
}

function Get-GpuInventory {
    # Win32_VideoController.AdapterRAM is a 32-bit field: it reads 4 GB or less for any bigger card. The display
    # driver's registry key has the real size as a 64-bit value, readable without admin rights.
    $class = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
    $sizes = @{}
    Get-ChildItem -LiteralPath $class -ErrorAction SilentlyContinue | ForEach-Object {
        $p = Get-ItemProperty -LiteralPath $_.PSPath -ErrorAction SilentlyContinue
        if ($null -ne $p) {
            $names = @($p.PSObject.Properties | ForEach-Object { $_.Name })
            if ($names -ccontains 'DriverDesc' -and $names -ccontains 'HardwareInformation.qwMemorySize') {
                $sizes[[string]$p.DriverDesc] = ConvertTo-ByteCount $p.'HardwareInformation.qwMemorySize'
            }
        }
    }
    Get-CimInstance -ClassName Win32_VideoController | ForEach-Object {
        $name = [string]$_.Name
        $vram = ConvertTo-ByteCount $_.AdapterRAM
        if ($sizes.ContainsKey($name)) { $vram = $sizes[$name] }
        [pscustomobject]@{ Name = $name; AdapterCompatibility = [string]$_.AdapterCompatibility; VramBytes = $vram }
    }
}

function Expand-PinnedZip {
    # tar.exe (bsdtar, Windows 10 1803+) reads zip, refuses absolute and .. paths, and is far faster than
    # Expand-Archive on 5.1 for Ollama's 1.7 GB. -Keep: extract over what is there (the ROCm part).
    # Windows' own tar by full path: a GNU tar earlier on PATH (Git's usr\bin) reads C:\ as a remote host.
    param([Parameter(Mandatory)][string]$Zip, [Parameter(Mandatory)][string]$Destination, [switch]$Keep)
    if (-not $Keep -and (Test-Path -LiteralPath $Destination)) { Remove-Item -LiteralPath $Destination -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    & (Join-Path $env:SystemRoot 'System32\tar.exe') -xf $Zip -C $Destination
    if ($LASTEXITCODE -ne 0) { throw "Could not unpack $Zip (tar exit $LASTEXITCODE)." }
}

function Protect-FleetToken {
    # DPAPI for the current Windows user (ConvertFrom-SecureString without -Key): only this user on this PC can
    # read it back. The plain token never touches the disk.
    param([Parameter(Mandatory)][string]$Token, [Parameter(Mandatory)][string]$Path)
    $secure = ConvertTo-SecureString -String $Token -AsPlainText -Force
    [System.IO.File]::WriteAllText($Path, (ConvertFrom-SecureString -SecureString $secure), (New-Object System.Text.UTF8Encoding $false))
}

function Unprotect-FleetToken {
    param([Parameter(Mandatory)][string]$Path)
    $secure = ConvertTo-SecureString -String ([System.IO.File]::ReadAllText($Path).Trim())
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return [System.Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}

function Get-FleetShortcutFolder { Join-Path ([Environment]::GetFolderPath('Programs')) 'Fleet' }

function New-FleetShortcuts {
    # Start menu, this user only. File names cannot hold ':' on Windows, hence "Fleet - ...".
    param([Parameter(Mandatory)][string]$AppDir)
    $folder = Get-FleetShortcutFolder
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
    $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $links = [ordered]@{ 'Fleet - contribute GPU' = 'start.ps1'; 'Fleet - uninstall' = 'uninstall.ps1' }
    $shell = New-Object -ComObject WScript.Shell
    foreach ($name in $links.Keys) {
        $lnk = $shell.CreateShortcut((Join-Path $folder ($name + '.lnk')))
        $lnk.TargetPath = $powershell
        $lnk.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $AppDir $links[$name]) + '"'
        $lnk.WorkingDirectory = $AppDir
        $lnk.Save()
    }
}

function Remove-FleetShortcuts {
    $folder = Get-FleetShortcutFolder
    if (Test-Path -LiteralPath $folder) { Remove-Item -LiteralPath $folder -Recurse -Force }
}

function Stop-PrivateOllama {
    # Only processes running from FleetWorker\ollama: the contributor's own Ollama, if any, is left alone.
    param([Parameter(Mandatory)][string]$Root)
    $dir = (Join-Path $Root 'ollama') + [System.IO.Path]::DirectorySeparatorChar
    Get-Process -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and $_.Path.StartsWith($dir, [System.StringComparison]::OrdinalIgnoreCase) } |
        Stop-Process -Force -ErrorAction SilentlyContinue
}

function Enter-FleetLock {
    # One Fleet window, installer or uninstaller at a time for this Windows user. The held mutex, or $null.
    $created = $false
    $mutex = New-Object System.Threading.Mutex($true, 'Local\FleetWorker', [ref]$created)
    if ($created) { return $mutex }
    $mutex.Dispose()
    return $null
}

Export-ModuleMember -Function *-*
