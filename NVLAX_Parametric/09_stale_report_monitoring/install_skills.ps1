<#
.SYNOPSIS
Copy the stale-report skills and agent into the repo's .github folder so VS Code discovers them.
#>
[CmdletBinding()]
param([string]$RepoRoot = "")
$ErrorActionPreference = "Stop"
$pkg = Split-Path -Parent $PSCommandPath
if (-not $RepoRoot) { $RepoRoot = Split-Path -Parent (Split-Path -Parent $pkg) }
foreach ($d in Get-ChildItem (Join-Path $pkg "skills") -Directory) {
    $dest = Join-Path $RepoRoot ".github\skills\$($d.Name)"
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    Copy-Item -Path (Join-Path $d.FullName "*") -Destination $dest -Recurse -Force
    Write-Host "skill  -> $dest"
}
$agentDest = Join-Path $RepoRoot ".github\agents"
New-Item -ItemType Directory -Force -Path $agentDest | Out-Null
Copy-Item -Path (Join-Path $pkg "agents\*.agent.md") -Destination $agentDest -Force
Write-Host "agents -> $agentDest"
