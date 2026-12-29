#requires -Version 5.1

[CmdletBinding()]
param(
    [string]$WeeklyRunsDir = "R:\Products\NVL\NVL-AX\Weekly data pull",
    [string[]]$WorkWeeks = @(),
    [int]$MaxWorkWeeks = 1000,
    [string]$RetainedFolderName = "By-Class-TP-final",
    [string]$ManifestFolderName = "pilot_cleanup_manifests",
    [switch]$DeleteOriginals,
    [switch]$SkipValidation,
    [string]$PythonExe = "",
    [switch]$UpdateParquetStore,
    [int]$ParquetMaxUnits = 15000
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $PSCommandPath
$engineScript = Join-Path $scriptDir "start_nvlh_weekly_pilot_cleanup.ps1"

if (-not (Test-Path -LiteralPath $engineScript -PathType Leaf)) {
    throw "Engine cleanup script not found: $engineScript"
}

Write-Host "Running NVLAX weekly pilot cleanup engine" -ForegroundColor Cyan
Write-Host "Root: $WeeklyRunsDir"
Write-Host "WorkWeeks: $($WorkWeeks -join ', ')"

if ($WorkWeeks.Count -eq 0) {
    if (-not (Test-Path -LiteralPath $WeeklyRunsDir -PathType Container)) {
        throw "WeeklyRunsDir not found: $WeeklyRunsDir"
    }
    $weeks = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($file in Get-ChildItem -LiteralPath $WeeklyRunsDir -File -Filter 'Vmin_????????.csv') {
        if ($file.Name -match '^Vmin_(?<date>\d{8})\.csv$') {
            $dateToken = $Matches['date']
            $date = [datetime]::ParseExact($dateToken, 'yyyyMMdd', [System.Globalization.CultureInfo]::InvariantCulture)
            $isoWeekType = [type]::GetType('System.Globalization.ISOWeek')
            if ($isoWeekType) {
                $year = [System.Globalization.ISOWeek]::GetYear($date)
                $week = [System.Globalization.ISOWeek]::GetWeekOfYear($date)
            }
            else {
                $calendar = [System.Globalization.CultureInfo]::InvariantCulture.Calendar
                $year = $date.Year
                $week = $calendar.GetWeekOfYear($date, [System.Globalization.CalendarWeekRule]::FirstFourDayWeek, [System.DayOfWeek]::Monday)
            }
            [void]$weeks.Add(('WW{0}_{1}' -f $week, $year))
        }
    }
    $WorkWeeks = @($weeks | Sort-Object)
}
if ($WorkWeeks.Count -eq 0) {
    throw 'No Vmin_YYYYMMDD.csv weekly finals found and no WorkWeeks were supplied.'
}

& $engineScript `
    -WeeklyRunsDir $WeeklyRunsDir `
    -WorkWeeks $WorkWeeks `
    -MaxWorkWeeks $MaxWorkWeeks `
    -RetainedFolderName $RetainedFolderName `
    -ManifestFolderName $ManifestFolderName `
    -DeleteOriginals:$DeleteOriginals `
    -SkipValidation:$SkipValidation `
    -PythonExe $PythonExe

if ($UpdateParquetStore) {
    # Post-organization step (opt-in): ingest per-TP CSVs into the Parquet store, report retention (no deletion), build the single HTML.
    $py = if ($PythonExe) { $PythonExe } else { "python" }
    $storeScript = Join-Path $scriptDir "..\..\parametric-analysis\parametric-tabs\weekly_parquet_store.py"
    $csvDir = Join-Path $WeeklyRunsDir $RetainedFolderName
    $store = Join-Path $WeeklyRunsDir "Parquet_store"
    Write-Host "Updating Parquet store: $store" -ForegroundColor Cyan
    & $py $storeScript run --csv-dir $csvDir --store $store --max-units $ParquetMaxUnits
    if ($LASTEXITCODE -ne 0) { throw "Parquet store update failed (exit $LASTEXITCODE)" }
}
