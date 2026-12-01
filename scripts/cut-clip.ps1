<#
Cuts one shot of game footage into the clip(s) a pass 1 job takes as input (Q156).

  ./scripts/cut-clip.ps1 -Source <video> -Start 83.5 -Duration 12 -OutDir <dir outside the repo>

-Start and -Duration are in seconds. Each clip is H.264 (crf 23, yuv420p), 720 pixels high, with NO audio (-an),
and +faststart. A shot longer than 30 s is split into pieces of at most 30 s that overlap by 1 s, so no moment
falls on a cut. For every piece it prints one line: the clip's path, a tab, and its SHA-256: that hash is the job's
input_sha256 (`fleet-enqueue --files` and the upload use it).

Clips are named <sha256>.mp4: the source's title never reaches a file name, a log or a bucket key. The same cut
twice gives the same hash only if ffmpeg produces identical bytes (same ffmpeg build), so keep the printed list.

Footage never goes under the repository: it refuses an -OutDir inside it (.gitignore's *.mp4 is a backstop, not
a plan) and says so. It also needs ffmpeg on the PATH (winget install Gyan.FFmpeg, or apt install ffmpeg).
#>
param(
  [Parameter(Mandatory)][string]$Source,
  [Parameter(Mandatory)][ValidateRange(0, [double]::MaxValue)][double]$Start,
  [Parameter(Mandatory)][ValidateRange(0.1, [double]::MaxValue)][double]$Duration,
  [Parameter(Mandatory)][string]$OutDir
)
$ErrorActionPreference = 'Stop'

$MaxPiece = 30.0   # seconds
$Overlap = 1.0     # seconds shared by neighbouring pieces

# The checks that need no ffmpeg come first, so they hold on any machine.
if (-not (Test-Path -LiteralPath $Source -PathType Leaf)) { throw "Source video not found." }
$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..')).TrimEnd('\', '/')
$out = [IO.Path]::GetFullPath($OutDir).TrimEnd('\', '/')
$sep = [IO.Path]::DirectorySeparatorChar
if (($out + $sep).StartsWith($repoRoot + $sep, [StringComparison]::OrdinalIgnoreCase)) {
  throw "Refusing: the output directory is inside the repository. Footage must never live under it; pick a directory elsewhere."
}
$ffmpeg = Get-Command ffmpeg -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $ffmpeg) {
  throw "ffmpeg was not found on the PATH. Install it (winget install Gyan.FFmpeg, or apt install ffmpeg) and open a new shell."
}
New-Item -ItemType Directory -Force -Path $out | Out-Null

# Pieces: [offset, length] from the start of the shot.
$pieces = @()
$offset = 0.0
while ($offset -lt $Duration) {
  $length = [Math]::Min($MaxPiece, $Duration - $offset)
  $pieces += , @($offset, $length)
  if ($offset + $length -ge $Duration) { break }
  $offset += $MaxPiece - $Overlap
}

$inv = [Globalization.CultureInfo]::InvariantCulture
foreach ($p in $pieces) {
  $temp = Join-Path $out (".cut-" + [guid]::NewGuid().ToString('N') + ".mp4")
  $ffArgs = @(
    '-y', '-hide_banner', '-loglevel', 'error',
    '-ss', ($Start + $p[0]).ToString($inv), '-i', $Source, '-t', $p[1].ToString($inv),
    '-an', '-vf', 'scale=-2:720',
    '-c:v', 'libx264', '-crf', '23', '-preset', 'veryfast', '-pix_fmt', 'yuv420p',
    '-movflags', '+faststart', $temp
  )
  & $ffmpeg.Source @ffArgs
  if ($LASTEXITCODE -ne 0) {
    Remove-Item -LiteralPath $temp -ErrorAction SilentlyContinue
    throw "ffmpeg failed (exit $LASTEXITCODE) on a piece of the shot."
  }
  $sha = (Get-FileHash -LiteralPath $temp -Algorithm SHA256).Hash.ToLowerInvariant()
  $final = Join-Path $out "$sha.mp4"
  if (Test-Path -LiteralPath $final) { Remove-Item -LiteralPath $temp } else { Move-Item -LiteralPath $temp -Destination $final }
  "$final`t$sha"
}
