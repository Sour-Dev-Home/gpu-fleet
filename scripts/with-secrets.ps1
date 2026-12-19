<#
Runs a command with secrets from the local "fleet" vault as environment variables, for that process only.
  ./scripts/with-secrets.ps1 -Names HF_TOKEN,KAGGLE_KEY -- uv run pytest
  ./scripts/with-secrets.ps1 -Names TF_VAR_broker_admin_token -- terraform plan
  ./scripts/with-secrets.ps1 -Map @{ FLEET_WORKER_TOKEN = 'FLEET_WORKER_TOKEN_LAPTOP' } -- uv run --project worker fleet-worker
-Names sets each secret under its own name; -Map sets variable = vault secret (a named worker token as the
FLEET_WORKER_TOKEN a worker reads). Both may be given. Nothing is written to disk; variables are removed when the
command ends.
#>
[CmdletBinding(PositionalBinding = $false)]   # the command's words go to $Command, never to -Names or -Map
param([string[]]$Names = @(), [hashtable]$Map = @{}, [Parameter(ValueFromRemainingArguments)][string[]]$Command)
$ErrorActionPreference = 'Stop'
if ($Names.Count -eq 0 -and $Map.Count -eq 0) { throw 'with-secrets.ps1: give -Names or -Map (which vault secrets to set)' }
if ($Command.Count -and $Command[0] -eq '--') { $Command = $Command[1..($Command.Count - 1)] }
$pairs = @($Names | ForEach-Object { , @($_, $_) }) + @($Map.GetEnumerator() | ForEach-Object { , @([string]$_.Key, [string]$_.Value) })
$set = @()
try {
  foreach ($p in $pairs) { Set-Item "env:$($p[0])" (Get-Secret -Name $p[1] -Vault fleet -AsPlainText); $set += $p[0] }
  & $Command[0] @($Command | Select-Object -Skip 1)
  exit $LASTEXITCODE
} finally { foreach ($n in $set) { Remove-Item "env:$n" -ErrorAction SilentlyContinue } }
