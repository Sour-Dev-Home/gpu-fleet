<#
Builds the contributor installer zip for one worker release (ADR 0044; docs/runbook.md "Adding a contributor").

  ./scripts/build-installer.ps1 -Version 0.0.13 -BrokerUrl https://<broker host> -ResultsHost <bucket>.s3.amazonaws.com

The tag must be worker-v0.0.13 or later: earlier releases have no app bundle, and their install.ps1 does not know one.
1. Downloads the worker-v<Version> release's app bundle (fleet-worker-app-<Version>.zip, ADR 0095) and its .sha256,
   checks the bundle with gh attestation verify (built by release-worker.yml from that tag on main, ADR 0030; the
   attested ref must be that tag and the attested commit the local tag's) and against the .sha256 file.
2. Takes installer/windows from that attested commit (git archive), so the zip installs exactly that release; the
   requirements ride in the bundle.
3. Writes the version, the broker URL, the results host and the bundle's name and SHA-256 into pins.json (uv and
   Ollama are pinned in the committed file), refuses if anything is still unpinned, zips it all into
   <OutDir>/fleet-installer-<Version>.zip and prints the zip's SHA-256.
The zip carries the broker's URL, which this public repository does not publish: send it privately, like the invite.
#>
param(
  [Parameter(Mandatory)][string]$Version,
  [Parameter(Mandatory)][string]$BrokerUrl,
  [Parameter(Mandatory)][string]$ResultsHost,
  [string]$OutDir = (Join-Path (Split-Path -Parent $PSScriptRoot) 'dist')
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$repoRoot = Split-Path -Parent $PSScriptRoot
Import-Module (Join-Path $repoRoot 'installer/windows/FleetInstaller.psm1') -Force

# Every check first: a refused call downloads nothing.
if ($Version -cnotmatch '^\d+\.\d+\.\d+\z') { throw '-Version must look like 0.0.6' }
if (-not (Test-BrokerUrl $BrokerUrl)) {
  throw '-BrokerUrl must be https://<host> in lower case, with no port, path or trailing slash (the invites carry the same string)'
}
if ($ResultsHost -cnotmatch '^[a-z0-9]([a-z0-9.-]*[a-z0-9])?\z') { throw '-ResultsHost must be a bare host name in lower case' }
$tag = "worker-v$Version"
$appName = "fleet-worker-app-$Version.zip"
$out = Join-Path $OutDir "fleet-installer-$Version.zip"
if (Test-Path -LiteralPath $out) { throw "$out exists; delete it first" }

$work = Join-Path ([IO.Path]::GetTempPath()) ('fleet-installer-' + [guid]::NewGuid().ToString('n'))
New-Item -ItemType Directory -Path $work | Out-Null
try {
  $repo = gh repo view --json nameWithOwner -q .nameWithOwner
  if ($LASTEXITCODE -ne 0) { throw 'gh repo view failed (gh auth login?)' }
  $release = Join-Path $work 'release'
  gh release download $tag -R $repo -p 'fleet-worker-app-*.zip' -p 'fleet-worker-app-*.zip.sha256' -D $release
  if ($LASTEXITCODE -ne 0) { throw "gh release download $tag failed" }
  $app = Join-Path $release $appName
  if (-not (Test-Path -LiteralPath $app)) { throw "$tag has no $appName (app bundles start with worker-v0.0.13)" }
  # The local tag's commit must be the one the attestation names (built from refs/tags/$tag at that commit): the
  # installer files below come from this commit, not from whatever the local tag points at.
  $commit = git -C $repoRoot rev-parse --verify --end-of-options "$tag^{commit}"
  if ($LASTEXITCODE -ne 0 -or [string]$commit -cnotmatch '^[0-9a-f]{40}\z') { throw "$tag is not a tag here (git fetch --tags first?)" }
  gh attestation verify $app -R $repo --source-ref "refs/tags/$tag" --source-digest $commit `
    --signer-workflow "$repo/.github/workflows/release-worker.yml"
  if ($LASTEXITCODE -ne 0) { throw "gh attestation verify refused ${appName} for $tag at ${commit}: do not ship it" }
  $sha = (Get-FileHash -LiteralPath $app -Algorithm SHA256).Hash.ToLowerInvariant()
  $listed = ((Get-Content -LiteralPath "$app.sha256" -Raw).Trim() -split '\s+')[0]
  if ($sha -cne $listed) { throw "$appName differs from its .sha256 file" }

  $src = Join-Path $work 'src.zip'
  git -C $repoRoot archive --format=zip -o $src $commit installer/windows
  if ($LASTEXITCODE -ne 0) { throw "git archive $tag failed (git fetch --tags first?)" }
  $tree = Join-Path $work 'tree'
  Expand-Archive -LiteralPath $src -DestinationPath $tree
  $stage = Join-Path $work 'stage'
  Copy-Item -LiteralPath (Join-Path $tree 'installer/windows') -Destination $stage -Recurse
  Copy-Item -LiteralPath $app -Destination $stage

  $pinsPath = Join-Path $stage 'pins.json'
  $text = [IO.File]::ReadAllText($pinsPath)
  $values = [ordered]@{
    '__VERSION__' = $Version; '__BROKER_URL__' = $BrokerUrl; '__RESULTS_HOST__' = $ResultsHost
    '__APP_FILE__' = $appName; '__APP_SHA256__' = $sha
  }
  foreach ($k in $values.Keys) { $text = $text.Replace($k, $values[$k]) }  # every value matched a strict pattern above
  [IO.File]::WriteAllText($pinsPath, $text, (New-Object System.Text.UTF8Encoding $false))
  # Check with the tag's own module, the one install.ps1 will use next to these pins.
  Import-Module (Join-Path $stage 'FleetInstaller.psm1') -Force
  $notReady = @(Test-ReleasePins -Pins (Read-Pins -Path $pinsPath))
  if ($notReady.Count -gt 0) { throw "pins.json is not ready: $($notReady -join ', ')" }

  New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
  Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $out
  "$((Get-FileHash -LiteralPath $out -Algorithm SHA256).Hash.ToLowerInvariant())  $(Split-Path -Leaf $out)"
} finally {
  Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
