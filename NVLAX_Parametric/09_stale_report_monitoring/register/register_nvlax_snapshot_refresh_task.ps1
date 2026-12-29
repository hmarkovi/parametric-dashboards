<#
.SYNOPSIS
Register the missing hourly NVLAX site snapshot refresh task (the root cause of the stale website).

.DESCRIPTION
Runs "refresh_snapshot.py --poll-once" every N minutes in the signed-in user context (Interactive), so R:/UNC
shares stay reachable. The publisher gates stay on; --force is never used. Nothing is registered unless -Install is given.
S4U is refused (cannot reach network shares). An Interactive task only runs while the user is signed in; the
independent sentinel (register_nvlax_stale_sentinel_task.ps1) alerts when that is not the case.
#>
[CmdletBinding()]
param(
    [string]$TaskName = "NVLAX Site Snapshot Refresh Hourly",
    [int]$EveryMinutes = 60,
    [string]$Python = "C:\Users\hmarkovi\AppData\Local\Programs\Python\Python312\python.exe",
    [string]$RefreshScript = "",
    [switch]$Install
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$pkg = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
if ([string]::IsNullOrWhiteSpace($RefreshScript)) {
    $RefreshScript = Join-Path (Split-Path -Parent $pkg) "08_django_site\tools\refresh_snapshot.py"
}
if (-not (Test-Path -LiteralPath $Python)) { throw "Python not found: $Python" }
if (-not (Test-Path -LiteralPath $RefreshScript)) { throw "Refresh script not found: $RefreshScript" }
$workDir = Split-Path -Parent (Split-Path -Parent $RefreshScript)
$action = New-ScheduledTaskAction -Execute $Python -Argument ('"{0}" --poll-once' -f $RefreshScript) -WorkingDirectory (Split-Path -Parent $workDir)
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddMinutes(10) -RepetitionInterval (New-TimeSpan -Minutes $EveryMinutes)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1)
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
Write-Host "Task: $TaskName every $EveryMinutes min as $identity (Interactive)"
Write-Host "Action: $Python `"$RefreshScript`" --poll-once"
if (-not $Install) { Write-Host "Preview only. Re-run with -Install to register." -ForegroundColor Yellow; return }
Register-ScheduledTask -TaskName $TaskName -Description "NVLAX site snapshot refresh (poll-once, gates on, no --force)" -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Get-ScheduledTask -TaskName $TaskName | Get-ScheduledTaskInfo | Select-Object TaskName, NextRunTime | Format-List
