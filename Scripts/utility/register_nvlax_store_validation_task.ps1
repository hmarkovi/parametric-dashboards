$ErrorActionPreference = 'Stop'
$taskName = 'NVLAX62A0H25 Store Validation 0730'
$script = 'C:\Users\hmarkovi\Downloads\parametric-dashboards\Scripts\parametric-analysis\parametric-tabs\validate_nvlax_store_nightly.ps1'
if (-not (Test-Path $script)) { throw "Validation script not found: $script" }

$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -Daily -At '07:30'
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -User $env:USERDOMAIN\$env:USERNAME -Force | Out-Null
Write-Output "Registered $taskName for 07:30 daily. It is not running now."
