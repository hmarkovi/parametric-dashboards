#requires -Version 5.1
<#
.SYNOPSIS
Scheduled entry point for the NVLAX weekly cleanup: merges the daily Vmin_YYYYMMDD.csv files of the most recent
ISO work weeks into By-Class-TP-final (one CSV per Class test program) and runs the independent validator.

.DESCRIPTION
Calls start_nvlax_weekly_pilot_cleanup.ps1 (engine: start_nvlh_weekly_pilot_cleanup.ps1) from this folder.
- Work weeks are computed from today (current + previous weeks, ISO-8601).
- Originals are NEVER deleted here (no -DeleteOriginals); the validator gate still runs for every week.
- Exit code 1 if any week fails validation.
Output is also written to <WeeklyRunsDir>\Weekly_cleanup_logs\weekly_cleanup_<yyyyMMdd_HHmmss>.log
#>
[CmdletBinding()]
param(
    [string]$WeeklyRunsDir = "R:\Products\NVL\NVL-AX\Weekly data pull",
    [int]$WeeksBack = 2,
    [string]$PythonExe = "C:\Users\hmarkovi\AppData\Local\Programs\Python\Python312\python.exe"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# Mapped drive letters do not exist in every logon session.
if (-not (Test-Path "R:\")) { net use "R:" "\\ger\ec\proj\ha\mmgbd\MMGBD_PSA" /persistent:no | Out-Null }

$calendar = [System.Globalization.CultureInfo]::InvariantCulture.Calendar
$weeks = New-Object System.Collections.Generic.List[string]
# Oldest first: later weeks must win on overlap.
for ($offset = $WeeksBack; $offset -ge 0; $offset--) {
    $date = (Get-Date).Date.AddDays(-7 * $offset)
    $thursday = $date.AddDays(3 - (([int]$date.DayOfWeek + 6) % 7))   # ISO week is defined by its Thursday
    $week = $calendar.GetWeekOfYear($thursday, [System.Globalization.CalendarWeekRule]::FirstFourDayWeek, [System.DayOfWeek]::Monday)
    $key = 'WW{0}_{1}' -f $week, $thursday.Year
    if (-not $weeks.Contains($key)) { $weeks.Add($key) }
}

$logDir = Join-Path $WeeklyRunsDir "Weekly_cleanup_logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir ("weekly_cleanup_{0:yyyyMMdd_HHmmss}.log" -f (Get-Date))

$engine = Join-Path $PSScriptRoot "start_nvlax_weekly_pilot_cleanup.ps1"
Start-Transcript -Path $log | Out-Null
$exit = 0
try {
    Write-Host ("Work weeks: {0}" -f ($weeks -join ', '))
    & $engine -WeeklyRunsDir $WeeklyRunsDir -WorkWeeks $weeks.ToArray() -MaxWorkWeeks $weeks.Count -PythonExe $PythonExe
    # The engine only warns on a failed validation; turn that into a non-zero exit code.
    $summary = Get-Content -LiteralPath (Join-Path $WeeklyRunsDir "By-Class-TP-final\pilot_cleanup_manifests\pilot_summary.json") -Raw | ConvertFrom-Json
    $failed = @($summary | Where-Object { -not $_.ValidationPassed })
    if ($failed.Count -gt 0) {
        Write-Host ("VALIDATION FAILED for: {0}" -f (($failed | ForEach-Object { $_.WorkWeek }) -join ', '))
        $exit = 1
    }
    else {
        Write-Host "ALL WEEKS VALIDATED"
    }
}
catch {
    Write-Host "CLEANUP FAILED: $($_.Exception.Message)"
    $exit = 1
}
finally {
    Stop-Transcript | Out-Null
}
exit $exit
