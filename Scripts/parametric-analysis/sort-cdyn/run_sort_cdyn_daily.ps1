<#
.SYNOPSIS
Daily Sort CDYN refresh: incremental store update from every configured source, verification, report build.

.DESCRIPTION
The 05:00 NVLAX daily build already runs this refresh (build_daily_report.py, non-fatal step).  Use this
script to run it on its own (manual run, or an extra scheduled run after a new source is added).
Sources are the adapters of sort_cdyn_store.py; today: ingest-class-store (Class-store history).  An all-Sort
feed (material that never reached Class) is added as another adapter and another line in $Steps below.

  .\run_sort_cdyn_daily.ps1                 refresh now
  .\run_sort_cdyn_daily.ps1 -Register       also create the daily scheduled task (default 06:30, current user)
#>
param(
    [string]$Python = 'C:\Users\hmarkovi\AppData\Local\Programs\Python\Python312\python.exe',
    [string]$PublishDir = 'R:\Products\NVL\NVL-AX\Parametric tools automation\Published',
    [switch]$Register,
    [string]$RunTime = '06:30',
    [string]$TaskName = 'NVLAX Sort CDYN Daily'
)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

if ($Register) {
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$($MyInvocation.MyCommand.Path)`" -Python `"$Python`" -PublishDir `"$PublishDir`""
    $trigger = New-ScheduledTaskTrigger -Daily -At $RunTime
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Force `
        -Description 'Incremental Sort CDYN store update and report build' | Out-Null
    Write-Host "Scheduled task '$TaskName' registered, daily at $RunTime."
}

$out = Join-Path $PublishDir 'SORT_CDYN_LATEST.html'
$tmp = "$out.building"
$Steps = @(
    @('sort_cdyn_store.py', 'ingest-class-store'),
    @('sort_cdyn_store.py', 'verify'),
    @('build_sort_cdyn_html.py', '--out', $tmp)
)
try {
    foreach ($s in $Steps) {
        & $Python (Join-Path $here $s[0]) @($s[1..($s.Count - 1)])
        if ($LASTEXITCODE) { throw "$($s -join ' ') failed (exit $LASTEXITCODE); previous report kept." }
    }
    Move-Item -LiteralPath $tmp -Destination $out -Force
    Write-Host "Sort CDYN report: $out"
} finally {
    Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
}
