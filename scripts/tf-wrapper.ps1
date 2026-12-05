<#
The gates every Terraform wrapper shares (ADR 0032, ADR 0064); dot-source it from a wrapper next to it:

  . (Join-Path $PSScriptRoot 'tf-wrapper.ps1')
  $stack = Resolve-TfStack -Wrapper 'tf-aws.ps1' -Stack 'infra/aws/fleet' -TfArgs $TfArgs
  $savedPlan = Assert-TfApplyGates -Wrapper 'tf-aws.ps1' -Stack $stack -TfArgs $TfArgs
  Invoke-TfStack -Stack $stack -SecretNames $SecretNames -TfArgs $TfArgs -Flags @('-input=false')
  exit $LASTEXITCODE

Refused: running outside the repository, no arguments, `destroy` with any spelling of -auto-approve, and any `apply`
that is not of a saved plan file (in the stack directory) at most 30 minutes old.
#>

# The stack's absolute path. Refuses when the current directory is not inside this repository (a copy of the script run
# from elsewhere) or when no Terraform subcommand was given.
function Resolve-TfStack([string]$Wrapper, [string]$Stack, [string[]]$TfArgs) {
  $repo = Split-Path -Parent $PSScriptRoot
  $path = Join-Path $repo $Stack
  $here = (Get-Location).ProviderPath
  $sep = [IO.Path]::DirectorySeparatorChar
  if (-not (Test-Path (Join-Path $path 'main.tf')) -or
      -not ($here + $sep).StartsWith($repo + $sep, [StringComparison]::OrdinalIgnoreCase)) {
    throw "$Wrapper must run from inside the gpu-fleet repository ($Stack not found under the current directory's repo)."
  }
  if (-not $TfArgs -or $TfArgs.Count -eq 0) { throw "usage: $Wrapper <terraform subcommand> [args]" }
  $path
}

# Is this `apply <planfile>`? Only when exactly one argument is not a flag and it is the last one, the argument before it
# is not a flag that takes a value, and that file exists in the stack directory.
function Test-TfSavedPlan([string]$Stack, [string[]]$TfArgs) {
  if ($TfArgs[0] -ne 'apply' -or $TfArgs.Count -lt 2) { return $false }
  $valueFlags = @('-var', '-var-file', '-target', '-replace', '-lock-timeout', '-parallelism')
  $rest = @($TfArgs | Select-Object -Skip 1)
  $plain = @($rest | Where-Object { -not $_.StartsWith('-') })
  $last = $rest[-1]
  $before = if ($rest.Count -ge 2) { $rest[-2] } else { '' }
  $takesValue = ($valueFlags -contains $before) -or ($before -like '-state*' -and -not $before.Contains('='))
  # A bare file name only: `../../gcp/fleet/tfplan` would apply another stack's plan from this one's directory.
  $plain.Count -eq 1 -and $plain[0] -eq $last -and -not $takesValue -and (Split-Path -Leaf $last) -eq $last -and
    (Test-Path (Join-Path $Stack $last) -PathType Leaf)
}

# Throws on a refused command; returns whether the command applies a saved plan (which then takes no -var: Terraform
# refuses one with a saved plan, which already carries its variables).
function Assert-TfApplyGates([string]$Wrapper, [string]$Stack, [string[]]$TfArgs) {
  if ($TfArgs[0] -eq 'destroy' -and @($TfArgs | Where-Object { $_ -match '^--?auto-approve' }).Count -gt 0) {
    throw "$Wrapper refuses destroy -auto-approve: a destroy must show Terraform's yes prompt."
  }
  $saved = Test-TfSavedPlan -Stack $Stack -TfArgs $TfArgs
  if ($TfArgs[0] -eq 'apply' -and -not $saved) {
    throw "$Wrapper refuses an apply without a saved plan file: plan first with $Wrapper plan -out=tfplan, review it, then apply tfplan."
  }
  if ($saved) {
    # A saved plan describes the stack as it was then: an old one applies stale changes.
    $age = (Get-Date) - (Get-Item (Join-Path $Stack $TfArgs[-1])).LastWriteTime
    Write-Host ("Applying a plan file that is {0} minute(s) old." -f [int][Math]::Floor($age.TotalMinutes))
    if ($age.TotalMinutes -gt 30) {
      throw "$Wrapper refuses a plan file older than 30 minutes ($([int]$age.TotalMinutes) minutes): plan again with $Wrapper plan -out=tfplan, review it, then apply tfplan."
    }
  }
  $saved
}

# Runs `terraform -chdir=<stack> <subcommand> <Flags> <the caller's other arguments>` with the vault secrets as
# environment variables for that process only. The flags go right after the subcommand: Terraform stops reading flags
# at the first positional argument, so a flag after one (`apply tfplan -var ...`) fails as "Too many command line
# arguments". Terraform's output streams through untouched; its exit code is left in $LASTEXITCODE.
function Invoke-TfStack([string]$Stack, [string[]]$SecretNames, [string[]]$TfArgs, [string[]]$Flags = @()) {
  # @($null) is one empty argument, not none: a caller's empty $Flags must add nothing.
  $tf = @("-chdir=$Stack", $TfArgs[0]) + @($Flags | Where-Object { $_ }) + @($TfArgs | Select-Object -Skip 1)
  & (Join-Path $PSScriptRoot 'with-secrets.ps1') -Names $SecretNames -- terraform @tf
}
