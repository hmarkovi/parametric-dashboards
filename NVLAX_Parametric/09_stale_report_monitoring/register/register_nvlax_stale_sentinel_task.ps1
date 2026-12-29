<#
.SYNOPSIS
Register the stale-report sentinel (read-only freshness check + email) and, optionally, the triage auto-fix.

.DESCRIPTION
Preview unless -Install is given. Use on an always-on host for independence from the user session (the IIS
server is recommended); the host account needs read access to the site share and to the R:/UNC output share.
For a workstation use the default Interactive logon. S4U is refused (no network share access).
-WithTriage also registers a second task that runs triage_and_fix.py (safe auto-fix then notify).
#>
[CmdletBinding()]
param(
    [string]$TaskName = "NVLAX Stale Report Sentinel",
    [int]$EveryMinutes = 30,
    [int]$TriageEveryMinutes = 120,
    [string]$Python = "C:\Users\hmarkovi\AppData\Local\Programs\Python\Python312\python.exe",
    [string]$ConfigPath = "",
    [switch]$WithTriage,
    [switch]$Install
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$pkg = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
if (-not (Test-Path -LiteralPath $Python)) { throw "Python not found: $Python" }
$cfgArg = if ($ConfigPath) { ' --config "{0}"' -f $ConfigPath } else { "" }
$jobs = @(@{ Name = $TaskName; Script = Join-Path $pkg "tools\check_freshness.py"; Offset = 5; Every = $EveryMinutes })
if ($WithTriage) { $jobs += @{ Name = "NVLAX Stale Report Triage"; Script = Join-Path $pkg "tools\triage_and_fix.py"; Offset = 15; Every = $TriageEveryMinutes } }
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 3)
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
foreach ($j in $jobs) {
    if (-not (Test-Path -LiteralPath $j.Script)) { throw "Script not found: $($j.Script)" }
    $action = New-ScheduledTaskAction -Execute $Python -Argument ('"{0}"{1}' -f $j.Script, $cfgArg) -WorkingDirectory $pkg
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddMinutes($j.Offset) -RepetitionInterval (New-TimeSpan -Minutes $j.Every)
    Write-Host "Task: $($j.Name) every $($j.Every) min as $identity (Interactive)"
    if ($Install) {
        Register-ScheduledTask -TaskName $j.Name -Description "NVLAX stale report monitoring" -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
        Get-ScheduledTask -TaskName $j.Name | Get-ScheduledTaskInfo | Select-Object TaskName, NextRunTime | Format-List
    }
}
if (-not $Install) { Write-Host "Preview only. Re-run with -Install to register." -ForegroundColor Yellow }
