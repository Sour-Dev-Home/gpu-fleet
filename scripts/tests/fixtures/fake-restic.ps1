# A stand-in for restic in scripts/tests/test_backup_review.py: records each call as one JSON line in $env:FAKE_LOG.
#   FAKE_CAT_EXIT      exit code of `cat config` (default 0; 10 = no repository, 12 = wrong password)
#   FAKE_FAIL_REPO     a repository string whose `backup` fails (exit 1)
#   FAKE_VIDEO_SRC     `restore` copies this file into --target (the restic restore layout is not reproduced)
#   FAKE_VIDEO_CORRUPT with FAKE_VIDEO_SRC: the restored copy gets one more byte
$record = [ordered]@{
  args         = @($args)
  repo         = $env:RESTIC_REPOSITORY
  has_password = [bool]$env:RESTIC_PASSWORD
  password     = $env:RESTIC_PASSWORD
  cwd          = (Get-Location).Path
}
if ($args[0] -eq 'backup') {
  $dir = $args | Where-Object { Test-Path -LiteralPath $_ -PathType Container } | Select-Object -First 1
  if ($dir) {
    $full = (Resolve-Path -LiteralPath $dir).Path
    $record.staged = @(Get-ChildItem -LiteralPath $full -Recurse -File -Force |
        ForEach-Object { $_.FullName.Substring($full.Length + 1).Replace('\', '/') } | Sort-Object)
  }
}
($record | ConvertTo-Json -Compress -Depth 4) | Add-Content -LiteralPath $env:FAKE_LOG -Encoding utf8
if ($args[0] -eq 'cat' -and $env:FAKE_CAT_EXIT) { exit [int]$env:FAKE_CAT_EXIT }
if ($args[0] -eq 'backup' -and $env:FAKE_FAIL_REPO -and $env:FAKE_FAIL_REPO -eq $env:RESTIC_REPOSITORY) { exit 1 }
if ($args[0] -eq 'restore' -and $env:FAKE_VIDEO_SRC) {
  $target = $args[$args.IndexOf('--target') + 1]
  New-Item -ItemType Directory -Force -Path $target | Out-Null
  $copy = Join-Path $target (Split-Path -Leaf $env:FAKE_VIDEO_SRC)
  Copy-Item -LiteralPath $env:FAKE_VIDEO_SRC -Destination $copy
  if ($env:FAKE_VIDEO_CORRUPT) { [IO.File]::AppendAllText($copy, 'x') }
}
exit 0
