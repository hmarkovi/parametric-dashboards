param(
    [Parameter(Mandatory=$true)][string[]]$BaselineLots,
    [Parameter(Mandatory=$true)][string[]]$CorrelationLots,
    [string]$BaselineTp = '',
    [string]$CorrelationTp = '',
    [string[]]$BaselineOperations = @(),
    [string[]]$CorrelationOperations = @(),
    [string[]]$BaselineVids = @(),
    [string[]]$CorrelationVids = @(),
    [string]$InputCsv = '',
    [string]$ReportConfig = '',
    [string]$AquaServer = 'GAR',
    [string]$AquaExe = '\\ger.corp.intel.com\ec\proj\ha\stav\DIS_Downloads\AquaHbase\AquaCMDClient\Client\AquaCmdLine.exe',
    [string]$OutputDir = 'R:\Products\NVL\NVL-AX\Parametric tools automation\Published\correlation-pass1',
    [switch]$OpenReport
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$python = 'C:\Users\hmarkovi\AppData\Local\Programs\Python\Python312\python.exe'
$repoRoot = Resolve-Path (Join-Path $PSScriptRoot '..\..\..')
if ([string]::IsNullOrWhiteSpace($ReportConfig)) {
    $ReportConfig = Join-Path $repoRoot 'Scripts\data-pulling\weekly-aqua-pull\config\NVLAX_6248only_AllBins_ReportConfig.txt'
}
$engineDir = $PSScriptRoot

if ([string]::IsNullOrWhiteSpace($InputCsv)) {
    $cacheDir = Join-Path $env:LOCALAPPDATA 'NVLAX\AquaCmdLine'
    New-Item -ItemType Directory -Path $cacheDir -Force | Out-Null
    $cachedExe = Join-Path $cacheDir 'AquaCmdLine.exe'
    if (-not (Test-Path -LiteralPath $cachedExe)) {
        if (-not (Test-Path -LiteralPath $AquaExe)) { throw "AquaCmdLine.exe not found: $AquaExe" }
        Copy-Item -LiteralPath $AquaExe -Destination $cachedExe -Force
    }

    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    $raw = Join-Path $env:TEMP ("correlation_pass1_" + $stamp + '.csv')
    $lots = (@($BaselineLots) + @($CorrelationLots) | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | ForEach-Object { $_.Trim().ToUpper() } | Select-Object -Unique) -join ','

    $aquaArgs = [System.Collections.Generic.List[string]]::new()
    $aquaArgs.AddRange([string[]]@('-aquaserver', $AquaServer, '-outputfilename', $raw))
    if (-not [string]::IsNullOrWhiteSpace($ReportConfig)) {
        if (-not (Test-Path -LiteralPath $ReportConfig)) { throw "ReportConfig not found: $ReportConfig" }
        $aquaArgs.AddRange([string[]]@('-ReportConfig', $ReportConfig))
    }
    if ($lots) { $aquaArgs.AddRange([string[]]@('-lots', $lots)) }
    if ($BaselineOperations.Count -gt 0 -or $CorrelationOperations.Count -gt 0) {
        $operations = (@($BaselineOperations) + @($CorrelationOperations) | Where-Object { $_ } | Select-Object -Unique) -join ','
        if ($operations) { $aquaArgs.AddRange([string[]]@('-operations', $operations)) }
    }

    & $cachedExe @aquaArgs
    if ($LASTEXITCODE -ne 0) { throw "AQUA query failed with exit code $LASTEXITCODE" }
    if (-not (Test-Path -LiteralPath $raw)) { throw "AQUA did not create $raw" }
    $InputCsv = $raw
}

$reportArgs = [System.Collections.Generic.List[string]]::new()
$reportArgs.Add((Join-Path $engineDir 'correlation_report.py'))
$reportArgs.AddRange([string[]]@('--input-csv', $InputCsv))
$reportArgs.Add('--baseline-lots'); $reportArgs.AddRange([string[]]$BaselineLots)
$reportArgs.Add('--correlation-lots'); $reportArgs.AddRange([string[]]$CorrelationLots)
if ($BaselineTp) { $reportArgs.AddRange([string[]]@('--baseline-tp', $BaselineTp)) }
if ($CorrelationTp) { $reportArgs.AddRange([string[]]@('--correlation-tp', $CorrelationTp)) }
if ($BaselineOperations.Count -gt 0) { $reportArgs.Add('--baseline-operation'); $reportArgs.AddRange([string[]]$BaselineOperations) }
if ($CorrelationOperations.Count -gt 0) { $reportArgs.Add('--correlation-operation'); $reportArgs.AddRange([string[]]$CorrelationOperations) }
if ($BaselineVids.Count -gt 0) { $reportArgs.Add('--baseline-vids'); $reportArgs.AddRange([string[]]$BaselineVids) }
if ($CorrelationVids.Count -gt 0) { $reportArgs.Add('--correlation-vids'); $reportArgs.AddRange([string[]]$CorrelationVids) }
$reportArgs.AddRange([string[]]@('--output-dir', $OutputDir))

& $python @reportArgs
if ($LASTEXITCODE -ne 0) { throw "Correlation report failed with exit code $LASTEXITCODE" }

if ($OpenReport) {
    $latest = Get-ChildItem -LiteralPath $OutputDir -Filter 'NVLAX_Correlation_Pass1_*.html' -File | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($latest) { Start-Process $latest.FullName }
}
