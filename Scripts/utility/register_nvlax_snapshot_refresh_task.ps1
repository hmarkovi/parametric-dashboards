[CmdletBinding()]
param(
    [string]$TaskName = "NVLAX Site Snapshot Refresh Hourly",
    [string]$PythonExe = "$env:USERPROFILE\.venvs\nvlax-site\Scripts\python.exe",
    [string]$StartTime = "06:00",
    [string]$EndTime = "20:00",
    [switch]$Install,
    [switch]$ReplaceExisting
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\.."))
$refreshScript = Join-Path $repoRoot "NVLAX_Parametric\08_django_site\tools\refresh_snapshot.py"
if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) {
    throw "Python interpreter not found: $PythonExe"
}
if (-not (Test-Path -LiteralPath $refreshScript -PathType Leaf)) {
    throw "Snapshot refresh script not found in canonical project: $refreshScript"
}

$start = [TimeSpan]::Parse($StartTime)
$end = [TimeSpan]::Parse($EndTime)
if ($end -le $start -or $end -gt [TimeSpan]::FromDays(1)) {
    throw "EndTime must be later than StartTime and within the same local day."
}
$duration = $end - $start
$now = Get-Date
$firstRun = $now.Date.Add($start)
if ($now -gt $now.Date.Add($end)) { $firstRun = $firstRun.AddDays(1) }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name

# Task Scheduler XML permits an hourly repetition window on a daily calendar
# trigger. InteractiveToken means it runs as this user only while signed in,
# preserving access to authenticated network shares without storing a password.
$pythonXml = [System.Security.SecurityElement]::Escape($PythonExe)
$scriptXml = [System.Security.SecurityElement]::Escape($refreshScript)
$userXml = [System.Security.SecurityElement]::Escape($identity)
$boundary = $firstRun.ToString("yyyy-MM-dd'T'HH:mm:ss")
$durationIso = "PT{0}H{1}M{2}S" -f [int]$duration.TotalHours, $duration.Minutes, $duration.Seconds
$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Poll and publish complete NVLAX site snapshots hourly. Requires the owner to be signed in for network-share access.</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <Repetition><Interval>PT1H</Interval><Duration>$durationIso</Duration><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>
      <StartBoundary>$boundary</StartBoundary><Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><UserId>$userXml</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable><RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand><Enabled>true</Enabled><Hidden>false</Hidden>
    <ExecutionTimeLimit>PT1H</ExecutionTimeLimit><Priority>7</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>$pythonXml</Command><Arguments>-B -u "$scriptXml" --poll-once</Arguments><WorkingDirectory>$( [System.Security.SecurityElement]::Escape($repoRoot) )</WorkingDirectory></Exec></Actions>
</Task>
"@

try {
  $null = [xml]$xml
}
catch {
  throw "Generated Task Scheduler XML is invalid: $($_.Exception.GetType().Name)"
}

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing -and -not $ReplaceExisting) {
    throw "Task '$TaskName' already exists. Review it and pass -ReplaceExisting only if replacing that exact task is intended."
}

Write-Host "Task name: $TaskName"
Write-Host "Identity: $identity (InteractiveToken; user must be signed in)"
Write-Host "Schedule: daily, hourly from $StartTime through $EndTime local time"
Write-Host "Python: $PythonExe"
Write-Host "Script: $refreshScript"
Write-Host "Install requested: $([bool]$Install)"
if (-not $Install) {
    Write-Host "No task changes made. Re-run with -Install to register this task."
    return
}

if ($existing) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}
Register-ScheduledTask -TaskName $TaskName -Xml $xml | Out-Null
Write-Host "Registered scheduled task: $TaskName"
