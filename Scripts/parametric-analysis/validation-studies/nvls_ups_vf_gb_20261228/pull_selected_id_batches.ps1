[CmdletBinding()]
param(
    [string]$SampleIdsPath = 'R:\Products\NVL\NVL-AX\Analysis\NVLS763C0H03U30S645_UPSVF_GB_500_20261228\selected_visual_ids.txt',
    [string]$SampleManifestCsv = 'R:\Products\NVL\NVL-AX\Analysis\NVLS763C0H03U30S645_UPSVF_GB_500_20261228\selected_visual_ids.csv',
    [string]$OutputDirectory = 'R:\Products\NVL\NVL-AX\Analysis\NVLS763C0H03U30S645_UPSVF_GB_500_20261228',
    [int]$BatchSize = 100,
    [string]$PullScript = (Join-Path $PSScriptRoot 'pull_nvls_ups_vf.ps1')
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if (-not (Test-Path -LiteralPath $SampleIdsPath -PathType Leaf)) {
    throw "Sample ID file not found: $SampleIdsPath"
}
if (-not (Test-Path -LiteralPath $PullScript -PathType Leaf)) {
    throw "AQUA pull script not found: $PullScript"
}
if (-not (Test-Path -LiteralPath $SampleManifestCsv -PathType Leaf)) {
    throw "Sample manifest CSV not found: $SampleManifestCsv"
}
if ($BatchSize -lt 1) {
    throw 'BatchSize must be positive.'
}

$visualIds = @(Get-Content -LiteralPath $SampleIdsPath | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$uniqueIds = @($visualIds | Sort-Object -Unique)
if ($visualIds.Count -ne 500 -or $uniqueIds.Count -ne 500) {
    throw "Expected exactly 500 unique Visual IDs; found $($visualIds.Count) rows and $($uniqueIds.Count) unique IDs."
}
$sourceRows = Import-Csv -LiteralPath $SampleManifestCsv
$lotByVisualId = @{}
foreach ($row in $sourceRows) {
    $visualId = [string]$row.VISUAL_ID
    if (-not [string]::IsNullOrWhiteSpace($visualId)) {
        $lotByVisualId[$visualId.Trim()] = [string]$row.Source_Lot_CLASSHOT
    }
}

New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
$results = [System.Collections.Generic.List[object]]::new()
$batchNumber = 0
for ($start = 0; $start -lt $visualIds.Count; $start += $BatchSize) {
    $batchNumber++
    $end = [Math]::Min($start + $BatchSize, $visualIds.Count)
    $batch = @($visualIds[$start..($end - 1)])
    $batchIdsPath = Join-Path $OutputDirectory ('selected_visual_ids_batch_{0:D3}.txt' -f $batchNumber)
    $batchOutputPath = Join-Path $OutputDirectory ('ups_vf_model_final_part_{0:D3}.csv' -f $batchNumber)
    if (Test-Path -LiteralPath $batchOutputPath) {
        throw "Refusing to overwrite existing batch output: $batchOutputPath"
    }

    $batchLots = @(
        foreach ($visualId in $batch) {
            if (-not $lotByVisualId.ContainsKey($visualId)) {
                throw "Selected Visual ID is missing from the source manifest: $visualId"
            }
            foreach ($lot in ($lotByVisualId[$visualId] -split ';')) {
                $cleanLot = $lot.Trim()
                if ($cleanLot) { $cleanLot }
            }
        }
    ) | Sort-Object -Unique
    if ($batchLots.Count -eq 0) {
        throw "Batch $batchNumber has no source lots; refusing an unrestricted no-date query."
    }
    $lotFilter = $batchLots -join ','

    [System.IO.File]::WriteAllLines($batchIdsPath, $batch, [System.Text.UTF8Encoding]::new($true))
    Write-Host "Pulling batch ${batchNumber}: $($batch.Count) IDs across $($batchLots.Count) source lots"
    & $PullScript -SampleIdsPath $batchIdsPath -ExpectedSampleSize $batch.Count -ProgramName '' -LotFilter $lotFilter -OutputPath $batchOutputPath
    if ($LASTEXITCODE -ne 0) {
        throw "AQUA batch $batchNumber failed with exit code $LASTEXITCODE."
    }
    if (-not (Test-Path -LiteralPath $batchOutputPath -PathType Leaf)) {
        throw "AQUA batch $batchNumber did not create an output CSV."
    }
    $item = Get-Item -LiteralPath $batchOutputPath
    $results.Add([pscustomobject]@{
        Batch = $batchNumber
        RequestedVisualIds = $batch.Count
        SourceLotCount = $batchLots.Count
        OutputPath = $item.FullName
        Bytes = $item.Length
        LastWriteTime = $item.LastWriteTime
    })
}

$manifestPath = Join-Path $OutputDirectory 'aqua_batch_pull_manifest.csv'
$results | Export-Csv -LiteralPath $manifestPath -NoTypeInformation -Encoding UTF8
$results | Format-Table -AutoSize
Write-Host "Manifest: $manifestPath"
