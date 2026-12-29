[CmdletBinding()]
param(
    [string]$SampleIdsPath = 'R:\Products\NVL\NVL-AX\Analysis\NVLS763C0H03U30S645_UPSVF_GB_500_20261228\selected_visual_ids.txt',
    [string]$OutputPath = 'R:\Products\NVL\NVL-AX\Analysis\NVLS763C0H03U30S645_UPSVF_GB_500_20261228\ups_vf_model_final_raw.csv',
    [string]$ProgramName = 'NVLS763C0H03U30S645',
    [string]$Operation = '6248',
    [string]$LotFilter = '',
    [string]$AquaServer = 'GER',
    [int]$DataSampling = 0,
    [int]$ExpectedSampleSize = 500,
    [string]$AquaExe = '\\HASAPP3301.ger.corp.intel.com\Installer\AquaHbase\AquaCMDClient\Client\AquaCmdLine.exe',
    [string]$ReportConfig = (Join-Path $PSScriptRoot 'NVLS_UPSVF_FV_MODEL_FINAL_6248_ReportConfig.txt')
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($DataSampling -lt 0) {
    throw 'DataSampling must be zero (use selected IDs) or a positive unit count.'
}
if ($ExpectedSampleSize -lt 0) {
    throw 'ExpectedSampleSize must be zero (any non-empty ID list) or a positive count.'
}
if ($DataSampling -eq 0 -and -not (Test-Path -LiteralPath $SampleIdsPath -PathType Leaf)) {
    throw "Sample ID file not found: $SampleIdsPath"
}
if (-not (Test-Path -LiteralPath $AquaExe -PathType Leaf)) {
    throw "AQUA command-line client not found: $AquaExe"
}
if (-not (Test-Path -LiteralPath $ReportConfig -PathType Leaf)) {
    throw "AQUA report config not found: $ReportConfig"
}
if (Test-Path -LiteralPath $OutputPath) {
    throw "Refusing to overwrite existing output: $OutputPath"
}

$visualIds = @()
if ($DataSampling -eq 0) {
    $visualIds = @(Get-Content -LiteralPath $SampleIdsPath | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    $uniqueIds = @($visualIds | Sort-Object -Unique)
    if ($visualIds.Count -lt 1 -or $visualIds.Count -ne $uniqueIds.Count) {
        throw "Expected a non-empty unique Visual ID list; found $($visualIds.Count) rows and $($uniqueIds.Count) unique IDs."
    }
    if ($ExpectedSampleSize -gt 0 -and $uniqueIds.Count -ne $ExpectedSampleSize) {
        throw "Expected $ExpectedSampleSize unique Visual IDs; found $($uniqueIds.Count)."
    }
}

$outputDirectory = Split-Path -Parent $OutputPath
New-Item -ItemType Directory -Force -Path $outputDirectory | Out-Null
$arguments = @(
    '-aquaserver', $AquaServer,
    '-ReportConfig', $ReportConfig,
    '-outputfilename', $OutputPath,
    '-operations', $Operation
)
if ($DataSampling -gt 0) {
    $arguments += @('-dataSampling', [string]$DataSampling)
} else {
    $arguments += @('-visualIds', ($visualIds -join ','))
}
if (-not [string]::IsNullOrWhiteSpace($LotFilter)) {
    $arguments += @('-lots', $LotFilter)
}
if (-not [string]::IsNullOrWhiteSpace($ProgramName)) {
    $arguments += @('-programNames', $ProgramName)
}

Write-Host "AQUA server: $AquaServer"
if ($DataSampling -gt 0) {
    Write-Host "AQUA random unit sample: $DataSampling"
} elseif ([string]::IsNullOrWhiteSpace($ProgramName)) {
    Write-Host 'Program: all matching program names for the selected Visual IDs'
} else {
    Write-Host "Program: $ProgramName"
}
Write-Host "Operation: $Operation"
if (-not [string]::IsNullOrWhiteSpace($LotFilter)) {
    Write-Host "Lot filter: $(@($LotFilter -split ',').Count) source lots"
}
if ($DataSampling -eq 0) {
    Write-Host "Requested Visual IDs: $($visualIds.Count)"
}
Write-Host "Output: $OutputPath"
& $AquaExe @arguments
$exitCode = $LASTEXITCODE
if ($exitCode -ne 0) {
    throw "AQUA exited with code $exitCode. Check the client output above."
}
if (-not (Test-Path -LiteralPath $OutputPath -PathType Leaf)) {
    throw 'AQUA returned success but did not create the requested CSV.'
}
Get-Item -LiteralPath $OutputPath | Select-Object FullName, Length, LastWriteTime
