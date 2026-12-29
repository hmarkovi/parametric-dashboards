[CmdletBinding()]
param(
    [string]$SampleManifestCsv = 'R:\Products\NVL\NVL-AX\Analysis\NVLS763C0H03U30S645_UPSVF_GB_500_20261228\selected_visual_ids.csv',
    [string]$OutputPath = 'R:\Products\NVL\NVL-AX\Analysis\NVLS763C0H03U30S645_UPSVF_GB_500_20261228\ups_vf_model_final_source_lots_raw.csv',
    [string]$Operation = '6248',
    [string]$AquaServer = 'GER',
    [string]$AquaExe = '\\HASAPP3301.ger.corp.intel.com\Installer\AquaHbase\AquaCMDClient\Client\AquaCmdLine.exe',
    [string]$ReportConfig = (Join-Path $PSScriptRoot 'NVLS_UPSVF_FV_MODEL_FINAL_6248_ReportConfig.txt')
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

foreach ($requiredFile in @($SampleManifestCsv, $AquaExe, $ReportConfig)) {
    if (-not (Test-Path -LiteralPath $requiredFile -PathType Leaf)) {
        throw "Required input file not found: $requiredFile"
    }
}
if (Test-Path -LiteralPath $OutputPath) {
    throw "Refusing to overwrite existing output: $OutputPath"
}

$rows = @(Import-Csv -LiteralPath $SampleManifestCsv)
$visualIds = @($rows | ForEach-Object { ([string]$_.VISUAL_ID).Trim() } | Where-Object { $_ } | Sort-Object -Unique)
if ($rows.Count -ne 500 -or $visualIds.Count -ne 500) {
    throw "Expected 500 manifest rows and 500 unique Visual IDs; found $($rows.Count) rows / $($visualIds.Count) IDs."
}

$lots = @(
    foreach ($row in $rows) {
        foreach ($lot in ([string]$row.Source_Lot_CLASSHOT -split ';')) {
            $cleanLot = $lot.Trim()
            if ($cleanLot) { $cleanLot }
        }
    }
) | Sort-Object -Unique
if ($lots.Count -eq 0) {
    throw 'No source lots were available for the selected Visual IDs.'
}
$missingLotRows = @($rows | Where-Object { [string]::IsNullOrWhiteSpace($_.Source_Lot_CLASSHOT) })
if ($missingLotRows.Count -gt 0) {
    throw "$($missingLotRows.Count) selected Visual IDs have no source lot; refusing a broader substitute query."
}

$outputDirectory = Split-Path -Parent $OutputPath
New-Item -ItemType Directory -Force -Path $outputDirectory | Out-Null
$arguments = @(
    '-aquaserver', $AquaServer,
    '-ReportConfig', $ReportConfig,
    '-outputfilename', $OutputPath,
    '-operations', $Operation,
    '-lots', ($lots -join ',')
)

Write-Host "AQUA server: $AquaServer"
Write-Host "Operation: $Operation"
Write-Host "Selected Visual IDs: $($visualIds.Count) (will be enforced during local calculation)"
Write-Host "Source lots: $($lots.Count)"
Write-Host 'Date filter: none'
Write-Host "Output: $OutputPath"
& $AquaExe @arguments
$exitCode = $LASTEXITCODE
if ($exitCode -ne 0) {
    throw "AQUA exited with code $exitCode. Check the client output above."
}
if (-not (Test-Path -LiteralPath $OutputPath -PathType Leaf)) {
    throw 'AQUA returned success but did not create the requested CSV.'
}

$manifest = [pscustomobject]@{
    CreatedLocal = (Get-Date).ToString('o')
    Server = $AquaServer
    Operation = $Operation
    DateFilter = $null
    SelectedVisualIdCount = $visualIds.Count
    SourceLotCount = $lots.Count
    SourceLots = $lots
    RawOutputPath = $OutputPath
    Notes = 'Raw pull is lot-filtered; downstream calculation must filter to the selected Visual IDs and keep program groups separate.'
}
$manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $outputDirectory 'lot_pull_scope_manifest.json') -Encoding UTF8
Get-Item -LiteralPath $OutputPath | Select-Object FullName, Length, LastWriteTime
