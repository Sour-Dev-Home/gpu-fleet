# Logic behind scripts/registry.ps1 (ADR 0058), dot-sourced by it and by scripts/tests/test_registry.py.
# Pure functions plus one orchestrator whose external commands (gcloud, terraform, the vault, the prompt) arrive as
# script blocks in $Ports, so tests run it with stand-ins. PowerShell 7 and 5.1.

$script:BrokerAddress = 'google_cloud_run_v2_service.broker[0]'
$script:PinPattern = "(?m)^[ \t]*'worker_registry_version=(\d+)'"
$script:RegistryPathPattern = '^template\[0\]\.containers\[0\]\.env\[(\d+)\]\.value_source\[0\]\.secret_key_ref\[0\]\.version$'
$script:MaxEntries = 64 # the broker's own bound (registry.py MAX_ENTRIES)

function Get-PinnedRegistryVersion {
  param([Parameter(Mandatory)][string]$Text)
  $found = [regex]::Matches($Text, $script:PinPattern)
  if ($found.Count -ne 1) { throw "tf-fleet.ps1: expected exactly one 'worker_registry_version=<number>' pin, found $($found.Count) (a pin of 'latest' is not a version this tool can read)" }
  [int]$found[0].Groups[1].Value
}

function Set-PinnedRegistryVersion {
  # Rewrites the digits of the one pin line and nothing else (line endings included).
  param([Parameter(Mandatory)][string]$Text, [Parameter(Mandatory)][int]$Version)
  [void](Get-PinnedRegistryVersion -Text $Text)
  $re = New-Object System.Text.RegularExpressions.Regex("(?m)^([ \t]*'worker_registry_version=)\d+(')")
  $re.Replace($Text, ('${1}' + $Version + '${2}'), 1)
}

function Get-TokenDigest {
  param([Parameter(Mandatory)][string]$Token)
  $sha = [System.Security.Cryptography.SHA256]::Create()
  try { ($sha.ComputeHash([System.Text.Encoding]::ASCII.GetBytes($Token)) | ForEach-Object { $_.ToString('x2') }) -join '' }
  finally { $sha.Dispose() }
}

function Test-TokenDigestText {
  # A hash sent from another machine (ADR 0118): exactly what Get-TokenDigest makes, or refused. -cnotmatch and \z as below.
  param([string]$Text)
  if ($Text -cnotmatch '^[0-9a-f]{64}\z') { throw '-Sha256 must be 64 lower-case hex characters (the SHA-256 new-worker-token.ps1 printed)' }
  $Text
}

function Test-RegistryName {
  # -cnotmatch and \z: ValidatePattern ignores case and lets a trailing newline through; the broker does not.
  param([string]$Name)
  if ($Name -cnotmatch '^[a-z0-9-]{1,32}\z') { throw "name '$Name' must be 1-32 lower-case letters, digits or '-'" }
}

function ConvertFrom-RegistryJson {
  param([Parameter(Mandatory)][string]$Json)
  try { $doc = $Json | ConvertFrom-Json } catch { throw 'the live registry is not valid JSON' }
  $props = @($doc.PSObject.Properties.Name)
  if ($props.Count -ne 1 -or $props[0] -ne 'tokens') { throw 'the live registry must be {"tokens": [...]}' }
  , @($doc.tokens)
}

function ConvertTo-RegistryJson {
  param([Parameter(Mandatory)][object[]]$Entries)
  $wrapper = [ordered]@{ tokens = @($Entries) }
  $wrapper | ConvertTo-Json -Depth 8 -Compress
}

function Get-RegistryPlan {
  <# Pure: returns @{ Entries = <new list>; Changes = <rows of name, change, clearance, role> }; throws on a refusal.
     $Tokens: name -> token text, for add only. $GivenDigests: name -> the token's SHA-256 (64 lower-case hex) when the
     token was made on another machine and only its hash came here (ADR 0118); it wins over $Tokens. #>
  param(
    [Parameter(Mandatory)][ValidateSet('add', 'remove')][string]$Action,
    [Parameter(Mandatory)][object[]]$Live,
    [Parameter(Mandatory)][string[]]$Names,
    [hashtable]$Tokens = @{},
    [hashtable]$GivenDigests = @{},
    [string[]]$Clearance,
    [string]$Role = 'worker',
    [int]$MaxLeases = 0
  )
  $Names = @($Names | ForEach-Object { $_ })
  foreach ($n in $Names) { Test-RegistryName $n }
  if (@($Names | Select-Object -Unique).Count -ne $Names.Count) { throw 'a name is listed twice' }
  $present = @($Live | ForEach-Object { $_.name })
  $rows = @()
  if ($Action -eq 'add') {
    $clr = @($Clearance | Where-Object { $_ } | Select-Object -Unique)
    if ($clr.Count -eq 0) { throw '-Clearance is required when adding (footage, derived, open)' }
    foreach ($c in $clr) { if ($c -cnotin @('footage', 'derived', 'open')) { throw "clearance '$c' is not footage, derived or open" } }
    if ($Role -cnotin @('worker', 'scaler', 'viewer')) { throw "role '$Role' is not worker, scaler or viewer" }
    if ($MaxLeases -lt 0 -or $MaxLeases -gt 1000) { throw '-MaxLeases must be a whole number from 1 to 1000' }
    $digests = @{}
    foreach ($e in $Live) { $digests[[string]$e.sha256] = $e.name }
    $new = @()
    foreach ($n in $Names) {
      if ($present -ccontains $n) { throw "'$n' is already in the live registry (to replace its token: remove it, then make a new one under a new name)" }
      $digest = if ($GivenDigests.ContainsKey($n)) { Test-TokenDigestText $GivenDigests[$n] } else { Get-TokenDigest -Token $Tokens[$n] }
      if ($digests.ContainsKey($digest)) { throw "the token for '$n' is already registered as '$($digests[$digest])'" }
      $digests[$digest] = $n
      $entry = [ordered]@{ name = $n; sha256 = $digest; clearance = @($clr) }
      if ($Role -ne 'worker') { $entry.role = $Role }
      if ($MaxLeases -gt 0) { $entry.max_leases = $MaxLeases }
      $new += , $entry
      $rows += , [pscustomobject]@{ change = 'add'; name = $n; clearance = ($clr -join ','); role = $Role }
    }
    $entries = @($Live) + $new
    if ($entries.Count -gt $script:MaxEntries) { throw "the registry would hold $($entries.Count) entries; the broker accepts at most $script:MaxEntries" }
  } else {
    foreach ($n in $Names) {
      if ($present -cnotcontains $n) { throw "'$n' is not in the live registry (it has: $($present -join ', '))" }
    }
    $entries = @($Live | Where-Object { $Names -cnotcontains $_.name })
    if ($entries.Count -eq 0) { throw 'refusing to remove the last entry: the broker will not start with an empty registry' }
    foreach ($e in $Live) {
      if ($Names -ccontains $e.name) {
        $role = if ($e.PSObject.Properties['role']) { $e.role } else { 'worker' }
        $rows += , [pscustomobject]@{ change = 'remove'; name = $e.name; clearance = (@($e.clearance) -join ','); role = $role }
      }
    }
  }
  @{ Entries = $entries; Changes = $rows }
}

function Get-JsonDiffPaths {
  # Paths (a.b[0].c) where $Before and $After differ, skipping what $Unknown (Terraform's after_unknown) marks as unknown.
  param($Before, $After, $Unknown, [string]$Path = '')
  if ($Unknown -is [bool] -and $Unknown) { return }
  $isObj = { param($x) $x -is [System.Management.Automation.PSCustomObject] }
  $isArr = { param($x) $x -is [System.Array] }
  if ((& $isObj $Before) -and (& $isObj $After)) {
    $keys = @($Before.PSObject.Properties.Name) + @($After.PSObject.Properties.Name) | Select-Object -Unique
    foreach ($k in $keys) {
      $u = $null
      if ((& $isObj $Unknown) -and $Unknown.PSObject.Properties[$k]) { $u = $Unknown.$k }
      $b = if ($Before.PSObject.Properties[$k]) { , $Before.$k } else { $null }
      $a = if ($After.PSObject.Properties[$k]) { , $After.$k } else { $null }
      $p = if ($Path) { "$Path.$k" } else { $k }
      Get-JsonDiffPaths -Before $b -After $a -Unknown $u -Path $p
    }
  } elseif ((& $isArr $Before) -and (& $isArr $After)) {
    $n = [Math]::Max($Before.Count, $After.Count)
    for ($i = 0; $i -lt $n; $i++) {
      $u = $null
      if ((& $isArr $Unknown) -and $i -lt $Unknown.Count) { $u = $Unknown[$i] }
      if ($i -ge $Before.Count -or $i -ge $After.Count) { "$Path[$i]"; continue }
      Get-JsonDiffPaths -Before $Before[$i] -After $After[$i] -Unknown $u -Path "$Path[$i]"
    }
  } else {
    if (($null -eq $Before) -and ($null -eq $After)) { return }
    if ((& $isObj $Before) -or (& $isObj $After) -or (& $isArr $Before) -or (& $isArr $After) -or ($Before -cne $After) -or ($null -eq $Before) -ne ($null -eq $After)) { $Path }
  }
}

function Test-RegistryOnlyPlan {
  <# Throws unless `terraform show -json` of the plan changes exactly one thing: the FLEET_WORKER_TOKENS secret version
     on the broker service. Any other resource change (destroy, create, replace, update) is a refusal. #>
  param([Parameter(Mandatory)][string]$PlanJson, [Parameter(Mandatory)][int]$ExpectedVersion)
  try { $plan = $PlanJson | ConvertFrom-Json } catch { throw 'the plan JSON could not be read' }
  $imports = @($plan.resource_changes | Where-Object { $_ -and $_.change -and $_.change.PSObject.Properties['importing'] -and $_.change.importing })
  if ($imports.Count -gt 0) { throw "the plan imports resources: $(($imports | ForEach-Object { $_.address }) -join '; ')" }
  if ($plan.PSObject.Properties['output_changes'] -and $plan.output_changes) {
    $outs = @($plan.output_changes.PSObject.Properties | Where-Object { (@($_.Value.actions) -join ',') -cne 'no-op' } | ForEach-Object { "$($_.Name) ($(@($_.Value.actions) -join ','))" })
    if ($outs.Count -gt 0) { throw "the plan changes outputs (output_changes): $($outs -join '; ')" }
  }
  foreach ($rc in @($plan.resource_changes | Where-Object { $_ })) {
    # A read whose config is unknown until apply carries an action_reason: it is not the plain refresh it looks like.
    # read_because_check_nested is the one allowed reason: a data source inside a `check` block (cloudrun.tf's
    # broker_is_public) is always planned this way, and a check-nested read never changes infrastructure.
    if ((@($rc.change.actions) -join ',') -ceq 'read' -and $rc.PSObject.Properties['action_reason'] -and $rc.action_reason -and $rc.action_reason -cne 'read_because_check_nested') {
      throw "the plan has a read of $($rc.address) with an action_reason ($($rc.action_reason)): $($rc.address) is not a plain refresh"
    }
    if ($rc.PSObject.Properties['previous_address'] -and $rc.previous_address) {
      throw "the plan moves a resource (previous_address $($rc.previous_address) -> $($rc.address))"
    }
  }
  $changes = @($plan.resource_changes | Where-Object { $_ -and (@($_.change.actions) -join ',') -notin @('no-op', 'read') })
  if ($changes.Count -eq 0) { throw 'the plan changes nothing: the broker would not serve the new registry version' }
  $others = @($changes | Where-Object { $_.address -cne $script:BrokerAddress })
  if ($others.Count -gt 0) {
    $list = ($others | ForEach-Object { "$($_.address) ($(@($_.change.actions) -join ','))" }) -join '; '
    throw "the plan touches more than the registry version: $list"
  }
  $c = $changes[0]
  if ($changes.Count -ne 1 -or (@($c.change.actions) -join ',') -cne 'update') {
    throw "the plan does not update $script:BrokerAddress in place (actions: $(@($c.change.actions) -join ','))"
  }
  $paths = @(Get-JsonDiffPaths -Before $c.change.before -After $c.change.after -Unknown $c.change.after_unknown)
  if ($paths.Count -eq 0) { throw 'the plan has no visible difference on the broker' }
  foreach ($p in $paths) {
    $m = [regex]::Match($p, $script:RegistryPathPattern)
    if (-not $m.Success) { throw "the plan changes more than the registry version on the broker: $p" }
    $env = $c.change.after.template[0].containers[0].env[[int]$m.Groups[1].Value]
    if ($env.name -cne 'FLEET_WORKER_TOKENS') { throw "the plan changes the secret version of $($env.name), not FLEET_WORKER_TOKENS" }
    $got = $env.value_source[0].secret_key_ref[0].version
    if ([string]$got -cne [string]$ExpectedVersion) { throw "the plan serves registry version '$got', expected $ExpectedVersion" }
  }
}

function Get-ServedRegistryVersion {
  # The secret version the live broker's FLEET_WORKER_TOKENS points at, from `gcloud run services describe --format=json`.
  param([Parameter(Mandatory)][string]$Json)
  try { $svc = $Json | ConvertFrom-Json } catch { throw 'the broker service description is not valid JSON' }
  $found = @()
  foreach ($c in @($svc.spec.template.spec.containers)) {
    foreach ($e in @($c.env)) {
      if ($e.name -ceq 'FLEET_WORKER_TOKENS') { $found += , ([string]$e.valueFrom.secretKeyRef.key) }
    }
  }
  $ready = if ($svc.PSObject.Properties['status'] -and $svc.status) { $svc.status } else { $null }
  if (-not $ready -or -not $ready.latestReadyRevisionName -or $ready.latestReadyRevisionName -cne $ready.latestCreatedRevisionName) {
    throw "the broker's latest revision is not ready (latestReadyRevisionName must equal latestCreatedRevisionName): a rollout is in flight or failed, so the served version is not settled"
  }
  # All traffic must go to the latest revision (a pinned older revision would keep serving the old registry).
  $traffic = @(if ($ready.PSObject.Properties['traffic'] -and $ready.traffic) { $ready.traffic })
  $toLatest = @($traffic | Where-Object { $_.percent -eq 100 -and (($_.PSObject.Properties['latestRevision'] -and $_.latestRevision -eq $true) -or ($_.PSObject.Properties['revision'] -and $_.revision -ceq $ready.latestReadyRevisionName)) })
  if ($traffic.Count -ne 1 -or $toLatest.Count -ne 1) {
    throw "the broker's traffic does not go 100% to the latest revision (status.traffic): a pinned older revision or a split would not serve the new registry, so the served version is not settled"
  }
  if ($found.Count -ne 1) { throw "expected exactly one FLEET_WORKER_TOKENS secret reference on the broker, found $($found.Count)" }
  if ($found[0] -cnotmatch '^\d+\z') { throw "the broker serves FLEET_WORKER_TOKENS at '$($found[0])', not a version number (latest cannot be compared with the pin)" }
  [int]$found[0]
}

function Get-EnabledVersionNumbers {
  param([Parameter(Mandatory)][hashtable]$Ports)
  $nums = @()
  foreach ($line in @(& $Ports.NewestEnabled)) {
    foreach ($item in ("$line" -split '\s+')) {
      if ($item -eq '') { continue }
      $text = $item.Trim().Split('/')[-1]
      if ($text -cnotmatch '^\d+\z') { throw "could not read the enabled versions of the registry secret (got '$text')" }
      $nums += [int]$text
    }
  }
  if ($nums.Count -eq 0) { throw "could not read the enabled versions of the registry secret (none listed)" }
  , $nums
}

function Assert-RepoLocation {
  # The same check tf-fleet.ps1 makes, run BEFORE a version is added: from another folder the plan step would fail
  # after the add and leave an unserved version behind.
  param([Parameter(Mandatory)][string]$Repo, [Parameter(Mandatory)][string]$Here)
  $sep = [IO.Path]::DirectorySeparatorChar
  if (-not (Test-Path (Join-Path $Repo 'infra/gcp/fleet/main.tf')) -or
      -not ($Here + $sep).StartsWith($Repo + $sep, [StringComparison]::OrdinalIgnoreCase)) {
    throw "registry.ps1 must run from inside the gpu-fleet repository (infra/gcp/fleet not found under the current directory's repo); nothing was changed."
  }
}

function Assert-VaultOpen {
  # The plan step reads five secrets from the fleet vault: a locked vault must stop the run before Secret Manager is
  # written, not after (an add by hash reads no token, so nothing else would notice first).
  try { [void](Get-SecretInfo -Vault fleet -ErrorAction Stop) }
  catch { throw "the fleet vault is locked or unavailable: unlock it (Unlock-SecretStore) in this PowerShell, then run this again. Nothing was changed. ($($_.Exception.Message))" }
}

function Read-VaultToken {
  # A token from the fleet vault, or $null when it is not there. A locked or unreachable vault throws, so it is never
  # mistaken for a missing token. Get-SecretInfo answers "is it there" without reading the secret.
  param([Parameter(Mandatory)][string]$Name)
  try { $info = @(Get-SecretInfo -Vault fleet -Name $Name -ErrorAction Stop) }
  catch { throw "the fleet vault is locked or unavailable: unlock it (Unlock-SecretStore) or check it, then run this again. Nothing was changed. ($($_.Exception.Message))" }
  if ($info.Count -eq 0) { return $null }
  try { Get-Secret -Vault fleet -Name $Name -AsPlainText -ErrorAction Stop }
  catch { throw "the fleet vault is locked or unavailable: could not read $Name. Nothing was changed. ($($_.Exception.Message))" }
}

function Assert-ServedMatchesPin {
  # Refuses unless the broker serves the pinned version and no newer enabled version exists (an unapplied pin, another
  # clone, a concurrent run or a leftover from a killed run would otherwise be merged into or built on silently).
  param([Parameter(Mandatory)][int]$Pin, [Parameter(Mandatory)][hashtable]$Ports)
  $served = Get-ServedRegistryVersion -Json (& $Ports.ServedVersion)
  if ($served -ne $Pin) {
    throw ("the broker serves registry version $served but scripts/tf-fleet.ps1 pins $Pin (an unapplied pin, another clone, or a concurrent run). " +
      "Nothing was changed. If the pin is ahead of what is applied: finish that apply, or restore it with 'git checkout -- scripts/tf-fleet.ps1'. " +
      "If it is behind: 'git pull' the merged pin. Then run this again.")
  }
  # The port lists every enabled version (names or resource paths, one per line). The highest is taken here as a
  # number: gcloud's --sort-by on name compares text, so "9" would sort after "13".
  $nums = Get-EnabledVersionNumbers -Ports $Ports
  $newest = ($nums | Measure-Object -Maximum).Maximum
  if ($newest -gt $Pin) {
    throw ("the registry secret's newest enabled version is $newest but scripts/tf-fleet.ps1 pins $Pin and the broker serves ${served}: " +
      "a version nothing serves exists (a refused or killed run, or another operator mid-change). Nothing was changed. " +
      "If it is yours and unwanted: gcloud secrets versions disable $newest --secret=fleet-worker-tokens, then gcloud secrets versions destroy $newest --secret=fleet-worker-tokens. " +
      "If it is another operator's change, wait for it to be applied and pulled.")
  }
}

function Invoke-TfFleetPlan {
  # Runs tf-fleet.ps1 plan -out=tfplan, shows its output, and returns ONLY the exit code (a bare scriptblock would return
  # the output lines too, and `$code -ne 0` would then always be true).
  param([Parameter(Mandatory)][string]$TfFleetPath)
  & $TfFleetPath plan '-out=tfplan' | Out-Host
  [int]$LASTEXITCODE
}

function Invoke-RegistryChange {
  param(
    [Parameter(Mandatory)][ValidateSet('add', 'remove')][string]$Action,
    [Parameter(Mandatory)][string[]]$Names,
    [Parameter(Mandatory)][string]$TfFleetPath,
    [Parameter(Mandatory)][hashtable]$Ports,
    [string[]]$Clearance,
    [string]$Role = 'worker',
    [int]$MaxLeases = 0,
    [string]$Sha256,
    [switch]$Yes,
    [switch]$DryRun
  )
  & $Ports.CheckLocation   # first: a wrong-folder run adds nothing
  & $Ports.CheckVault      # then: a locked vault would stop the plan after the write
  $given = @{}
  if ($Sha256) {   # the token lives in another machine's vault; only its hash is here (ADR 0118)
    if ($Action -ne 'add' -or @($Names).Count -ne 1) { throw '-Sha256 registers one name being added: give exactly one name' }
    $given[@($Names)[0]] = Test-TokenDigestText $Sha256
  }
  $pinText = [System.IO.File]::ReadAllText($TfFleetPath)
  $live = Get-PinnedRegistryVersion -Text $pinText
  Assert-ServedMatchesPin -Pin $live -Ports $Ports   # the pin is only a claim until the broker agrees; then it IS the served version
  $liveEntries = ConvertFrom-RegistryJson -Json (& $Ports.ReadRegistry $live)

  $tokens = @{}
  if ($Action -eq 'add') {
    foreach ($n in @($Names)) {
      Test-RegistryName $n
      if ($given.ContainsKey($n)) { continue }   # registered by hash: the vault is never read
      $secret = 'FLEET_WORKER_TOKEN_' + $n.ToUpperInvariant().Replace('-', '_')
      $t = & $Ports.GetToken $secret
      if (-not $t) { throw "$secret is not in the fleet vault: make it first with scripts/new-worker-token.ps1 -Name $n" }
      $tokens[$n] = [string]$t
    }
  }
  $plan = Get-RegistryPlan -Action $Action -Live $liveEntries -Names $Names -Tokens $tokens -GivenDigests $given -Clearance $Clearance -Role $Role -MaxLeases $MaxLeases
  $tokens = $null

  Write-Host "Live registry: version $live, $(@($liveEntries).Count) entries. After: $(@($plan.Entries).Count) entries."
  foreach ($r in $plan.Changes) { Write-Host ("  {0,-7} {1,-20} clearance={2} role={3}" -f $r.change, $r.name, $r.clearance, $r.role) }
  if ($DryRun) { Write-Host 'Dry run: nothing changed.'; return @{ Status = 'dry-run'; LiveVersion = $live } }
  if (-not $Yes -and -not (& $Ports.Confirm 'Add this registry as a new version and plan the change? [y/N] ')) { throw 'cancelled: nothing changed' }

  # Before any write: the plan needs an initialized backend and a live AWS login (state is in S3). Init is idempotent
  # and fails on either, so a fresh worktree or an expired login stops here, not after a version is added.
  & $Ports.InitBackend
  # Before any write: an empty image variable plans a destroy of that service (count = var.x == null ? 0 : 1).
  $images = & $Ports.LiveImages
  foreach ($k in 'broker', 'killswitch', 'job') { if (-not $images[$k]) { throw "could not read the live $k image; nothing was changed" } }

  $new = [int](& $Ports.AddVersion (ConvertTo-RegistryJson -Entries $plan.Entries))
  if ($new -le $live) { throw "Secret Manager returned version $new, not newer than the pinned $live" }
  # Another operator may have added a version between the check at the start and this add: our registry was built from
  # $live, so theirs would be silently dropped. Destroyed versions leave gaps, so only ENABLED versions between count.
  $cleanup = "Undo your add: gcloud secrets versions disable $new --secret=fleet-worker-tokens, then gcloud secrets versions destroy $new --secret=fleet-worker-tokens (never $live, it is the one served)."
  try { $between = @((Get-EnabledVersionNumbers -Ports $Ports) | Where-Object { $_ -gt $live -and $_ -lt $new }) }
  catch { throw "could not recheck the enabled versions after adding version $new ($($_.Exception.Message)). The pin was not moved. $cleanup" }
  if ($between.Count -gt 0) {
    throw ("registry version(s) $($between -join ', ') were enabled between the pinned $live and the version just added ($new): another operator changed the registry meanwhile, and $new does not include their change. " +
      "The pin was not moved. Undo your add: gcloud secrets versions disable $new --secret=fleet-worker-tokens, then gcloud secrets versions destroy $new --secret=fleet-worker-tokens (never $live). " +
      "Then wait for their change to be applied and pulled, and run this again.")
  }
  $saved = @{}
  $vars = @{ TF_VAR_broker_image = $images.broker; TF_VAR_killswitch_image = $images.killswitch; TF_VAR_job_image = $images.job }
  foreach ($k in $vars.Keys) { $saved[$k] = [Environment]::GetEnvironmentVariable($k); [Environment]::SetEnvironmentVariable($k, $vars[$k]) }
  [System.IO.File]::WriteAllText($TfFleetPath, (Set-PinnedRegistryVersion -Text $pinText -Version $new))
  $ok = $false
  try {
    $code = @(& $Ports.Plan)
    if ($code.Count -ne 1 -or $code[0] -isnot [int]) { throw "the plan step returned more than an exit code ($($code.Count) values); refusing, because its output is not a verdict" }
    $code = $code[0]
    if ($code -ne 0) { throw "tf-fleet.ps1 plan failed (exit $code)" }
    Test-RegistryOnlyPlan -PlanJson (& $Ports.ShowPlan) -ExpectedVersion $new
    $ok = $true
  } finally {
    foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) }
    if (-not $ok) {
      [System.IO.File]::WriteAllText($TfFleetPath, $pinText)   # leave the pin where it was
      & $Ports.RemovePlan
      Write-Warning ("Refused. The pin is back at $live (if it is not: git checkout -- scripts/tf-fleet.ps1) and tfplan is deleted. " +
        "Registry version $new exists in Secret Manager but nothing serves it. Next: " +
        "gcloud secrets versions disable $new --secret=fleet-worker-tokens, then " +
        "gcloud secrets versions destroy $new --secret=fleet-worker-tokens (never version ${live}: it is the one served).")
    }
  }
  Write-Host "plan OK: only the registry version changes; review it, then ./scripts/tf-fleet.ps1 apply tfplan"
  Write-Host "Pin is now $new (commit it in a PR). After the apply, disable then destroy version $live, never $new."
  @{ Status = 'planned'; LiveVersion = $live; NewVersion = $new }
}
