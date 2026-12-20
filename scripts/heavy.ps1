# The memory gate (ADR 0122): scripts/heavy.ps1 <step> [--max-wait-min N] -- <command...>. Passes every argument and the exit code through.
$py = Join-Path $PSScriptRoot 'heavy.py'
if (Get-Command uv -ErrorAction SilentlyContinue) {
    & uv run -q --no-project python $py @args
} else {
    & python $py @args
}
exit $LASTEXITCODE
