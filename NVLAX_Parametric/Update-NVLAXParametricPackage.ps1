<#
.SYNOPSIS
  Refreshes the NVLAX_Parametric package: copies the latest version of every 'Packaged' file listed in MANIFEST.csv from its source
  location into the package folder, and reports what changed.  Run it before every documentation release.
.PARAMETER Check
  Report differences only; copy nothing.  Exit code 1 when a source is missing or a package copy is out of date.
#>
param([switch]$Check)
$ErrorActionPreference = 'Stop'
$pkg  = $PSScriptRoot
$repo = Split-Path $pkg -Parent
$rows = Import-Csv (Join-Path $pkg 'MANIFEST.csv') | Where-Object { $_.Status -eq 'Packaged' }
$new = 0; $updated = 0; $same = 0; $missing = @()
foreach ($r in $rows) {
    $src = Join-Path $repo $r.Source
    $dst = Join-Path $pkg $r.Package
    if (-not (Test-Path -LiteralPath $src)) { $missing += $r.Source; continue }
    $state = if (-not (Test-Path -LiteralPath $dst)) { 'new' }
             elseif ((Get-FileHash -LiteralPath $src).Hash -ne (Get-FileHash -LiteralPath $dst).Hash) { 'updated' } else { 'same' }
    switch ($state) { 'new' { $new++ } 'updated' { $updated++ } 'same' { $same++ } }
    if ($state -ne 'same') {
        Write-Host ("{0,-8} {1}" -f $state, $r.Package)
        if (-not $Check) {
            New-Item -ItemType Directory -Force -Path (Split-Path $dst -Parent) | Out-Null
            Copy-Item -LiteralPath $src -Destination $dst -Force
        }
    }
}
foreach ($m in $missing) { Write-Warning "MISSING source: $m" }
Write-Host ("Package files: {0} unchanged, {1} new, {2} updated, {3} missing source{4}" -f $same, $new, $updated, $missing.Count, $(if ($Check) { ' (check only)' }))
if ($missing.Count -or ($Check -and ($new + $updated))) { exit 1 }
