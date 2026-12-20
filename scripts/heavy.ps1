# The memory gate (ADR 0122): scripts/heavy.ps1 <step> [--max-wait-min N] -- <command...>. Passes every argument and the exit code through.
# Needs pwsh 7+: Windows PowerShell 5.1 mangles quoted arguments passed to native programs.
if ($PSVersionTable.PSVersion.Major -lt 7) {
    [Console]::Error.WriteLine('heavy: scripts/heavy.ps1 needs pwsh 7+ (Windows PowerShell 5.1 mangles quoted arguments). Run it with pwsh, or use scripts/heavy from Git Bash.')
    exit 2
}
$py = Join-Path $PSScriptRoot 'heavy.py'
if (Get-Command uv -ErrorAction SilentlyContinue) {
    & uv run -q --no-project python $py @args
} else {
    & python $py @args
}
exit $LASTEXITCODE
