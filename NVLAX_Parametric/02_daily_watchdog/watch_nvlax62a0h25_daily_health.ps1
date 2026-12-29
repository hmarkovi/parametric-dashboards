<#
.SYNOPSIS
Check whether the NVLAX62A0H25 5AM automation completed successfully and trigger a recovery run if it did not.

.DESCRIPTION
Performs a midday validation for the NVLAX daily workflow. It checks the output share for fresh status,
UPS VF, ILAS, and merged-output artifacts, and flags the run if any expected artifact is stale or missing.
If validation fails, it calls the production NVLAX recovery script to fill the missing-day gap.

The watchdog matches the current production NVLAX defaults:
- ProgramPattern: NVLAX62A0H25*
- LastNDaysTestEnd: 7
- OutputDirectory: \\ger\ec\proj\ha\mmgbd\MMGBD_PSA\Products\NVL\NVL-AX\Weekly data pull
#>

[CmdletBinding()]
param(
    [string]$OutputDirectory = "\\ger\ec\proj\ha\mmgbd\MMGBD_PSA\Products\NVL\NVL-AX\Weekly data pull",
    [string]$ProgramPattern = "NVLAX62A0H25*",
    [int]$LastNDaysTestStart = 0,
    [int]$LastNDaysTestEnd = 7,
    [int]$AquaPullTimeoutSeconds = 1800,
    [int]$AquaPullPollSeconds = 10,
    [double]$FreshnessThresholdHours = 12,
    [string]$RecoveryScriptPath = "",
    [string]$IlasScriptPath = "",
    [string]$MergeScriptPath = "",
    [string]$CoverageRecoveryScriptPath = "",
    [string]$AquaExe = "\\ger.corp.intel.com\ec\proj\ha\stav\DIS_Downloads\AquaHbase\AquaCMDClient\Client\AquaCmdLine.exe",
    [string]$AquaServer = "GER",
    [string]$ReportPath = "hmarkovi\BSAT_UPS2_POR_PTL_NVL WW12",
    [string]$Operations = "6248",
    [int]$AquaMaxRows = 150000,
    # All-bin pull (matches run_nvlax62a0h25_daily_full_analysis.ps1): config requiring only operation 6248; Bin 100 + Bin 14 units kept.
    [string]$ReportConfigPath = "",
    [switch]$LegacyBin100Only,
    [switch]$SkipCoverageCheck,
    [switch]$DryRun,
    [switch]$SkipRecovery,
    # After the checks/recovery, make sure the website serves the latest report (NVLAX_Parametric\09_stale_report_monitoring\tools\ensure_site_current.py;
    # stage complete store + refresh_snapshot, gates on, never --force). A failure is logged and emailed, it never changes the watchdog verdict.
    [switch]$SkipSitePublish,
    [string]$Python = "C:\Users\hmarkovi\AppData\Local\Programs\Python\Python312\python.exe"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function New-WarningLogEntry {
    param(
        [string]$LogPath,
        [string]$Message,
        [string]$FailureType,
        [string]$CheckTime,
        [bool]$RecoveryTriggered
    )

    $line = @(
        (Get-Date -Format "yyyy-MM-dd HH:mm:ss zzz"),
        $FailureType,
        $CheckTime,
        $RecoveryTriggered,
        $Message
    ) -join " | "

    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
}

function Test-FileIsFresh {
    param(
        [System.IO.FileInfo]$File,
        [datetime]$Cutoff
    )

    if ($null -eq $File) {
        return $false
    }

    return $File.LastWriteTime -ge $Cutoff
}

function Test-DirectoryIsFresh {
    param(
        [System.IO.DirectoryInfo]$Directory,
        [datetime]$Cutoff
    )

    if ($null -eq $Directory) {
        return $false
    }

    return $Directory.LastWriteTime -ge $Cutoff
}

function Get-FirstColumn {
    param([string[]]$Candidates, [string[]]$Available)
    foreach ($c in $Candidates) { if ($Available -contains $c) { return $c } }
    return $null
}

# Lots the daily pull would keep (not *MV, ran at CLASSHOT: same rule as aqua_nvlax_weekly_pull.ps1).
# Returns hashtable lot -> { Rows, Facility }.
function Get-KeptLotSummary {
    param([string]$CsvPath, [switch]$ApplyPullFilters)

    $rows = @(Import-Csv -LiteralPath $CsvPath)
    $summary = @{}
    if ($rows.Count -eq 0) { return $summary }
    $cols = $rows[0].PSObject.Properties.Name
    $lotCol = Get-FirstColumn -Candidates @("LOTFROMFS", "Lot", "LOT") -Available $cols
    $stepCol = Get-FirstColumn -Candidates @("RCS_PROCESSSTEP", "DevRevStep_CLASSHOT", "DEVREVSTEP_CLASSHOT") -Available $cols
    $facCol = Get-FirstColumn -Candidates @("Facility_CLASSHOT") -Available $cols
    $binIfaceCol = Get-FirstColumn -Candidates @("INTERFACE_BIN_CLASSHOT") -Available $cols
    $binFuncCol = Get-FirstColumn -Candidates @("FUNCTIONAL_BIN_CLASSHOT") -Available $cols
    if (-not $lotCol) { throw "No lot column in $CsvPath" }

    foreach ($row in $rows) {
        $lot = [string]$row.$lotCol
        if ([string]::IsNullOrWhiteSpace($lot)) { continue }
        if ($ApplyPullFilters) {
            if ($lot -like "*MV") { continue }
            if ($stepCol -and [string]::IsNullOrWhiteSpace([string]$row.$stepCol)) { continue }
            # Daily pull keeps Bin 100 (interface bin 1) and Bin 14 (functional bin 14*) units; other bins are only counted.
            if ($binIfaceCol -and $binFuncCol) {
                $isBin14 = ([string]$row.$binFuncCol).Trim() -like "14*"
                $isBin100 = ([string]$row.$binIfaceCol).Trim() -eq "1"
                if (-not ($isBin14 -or $isBin100)) { continue }
            }
        }
        if (-not $summary.ContainsKey($lot)) {
            $summary[$lot] = [pscustomobject]@{ Rows = 0; Facility = $(if ($facCol) { [string]$row.$facCol } else { "" }) }
        }
        $summary[$lot].Rows++
    }
    return $summary
}

function Get-SiteFromLot {
    param([string]$Lot, [string]$Facility)
    if (-not [string]::IsNullOrWhiteSpace($Facility)) { return $Facility }
    if ($Lot.Length -gt 0) { return "prefix_" + $Lot.Substring(0, 1) }
    return "unknown"
}

function Wait-StableFile {
    param([string]$Path, [int]$TimeoutSeconds, [int]$PollSeconds)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $last = -1; $stable = 0
    while ((Get-Date) -lt $deadline) {
        if (Test-Path -LiteralPath $Path) {
            $len = (Get-Item -LiteralPath $Path).Length
            if ($len -gt 0 -and $len -eq $last) { $stable++; if ($stable -ge 2) { return $true } }
            else { $stable = 0; $last = $len }
        }
        Start-Sleep -Seconds $PollSeconds
    }
    return $false
}

$scriptDir = Split-Path -Parent $PSCommandPath
if ([string]::IsNullOrWhiteSpace($RecoveryScriptPath)) {
    $RecoveryScriptPath = Join-Path $scriptDir "aqua_nvlax_weekly_pull.ps1"
}
if ([string]::IsNullOrWhiteSpace($ReportConfigPath)) {
    $ReportConfigPath = Join-Path $scriptDir "config\NVLAX_6248only_AllBins_ReportConfig.txt"
}
if (-not $LegacyBin100Only -and -not (Test-Path -LiteralPath $ReportConfigPath)) {
    throw "All-bin report config not found: $ReportConfigPath"
}
if ([string]::IsNullOrWhiteSpace($CoverageRecoveryScriptPath)) {
    $CoverageRecoveryScriptPath = Join-Path $scriptDir "run_nvlax62a0h25_daily_full_analysis.ps1"
}
if ([string]::IsNullOrWhiteSpace($IlasScriptPath)) {
    $scriptsRoot = Split-Path (Split-Path $scriptDir -Parent) -Parent
    $IlasScriptPath = Join-Path $scriptsRoot "parametric-analysis\ilas\aqua_nvlax_ilas_vmin_analysis.ps1"
}
if ([string]::IsNullOrWhiteSpace($MergeScriptPath)) {
    $scriptsRoot = Split-Path (Split-Path $scriptDir -Parent) -Parent
    $MergeScriptPath = Join-Path $scriptsRoot "utility\merge-ilas-into-upsvf.ps1"
}

if (-not (Test-Path -LiteralPath $RecoveryScriptPath)) {
    throw "Recovery script not found: $RecoveryScriptPath"
}
if (-not (Test-Path -LiteralPath $IlasScriptPath)) {
    throw "ILAS script not found: $IlasScriptPath"
}
if (-not (Test-Path -LiteralPath $MergeScriptPath)) {
    throw "Merge script not found: $MergeScriptPath"
}

$checkTime = Get-Date
$cutoff = $checkTime.AddHours(-$FreshnessThresholdHours)
$statusCsvPath = Join-Path $OutputDirectory "Weekly_Run_Status.csv"
$watchdogAuditCsv = Join-Path $OutputDirectory "NVLAX_daily_watchdog_audit.csv"
$watchdogWarningLog = Join-Path $OutputDirectory ("NVLAX_daily_watchdog_warning_{0}.log" -f $checkTime.ToString("yyyyMMdd_HHmmss"))

$failureType = "SUCCESS"
$missingArtifacts = New-Object System.Collections.Generic.List[string]
$notes = New-Object System.Collections.Generic.List[string]

if (-not (Test-Path -LiteralPath $OutputDirectory)) {
    $failureType = "automation"
    $missingArtifacts.Add("OutputDirectoryMissing")
    $notes.Add("Output directory does not exist: $OutputDirectory")
}
else {
    $items = Get-ChildItem -LiteralPath $OutputDirectory -Force -ErrorAction SilentlyContinue
    if ($null -eq $items -or $items.Count -eq 0) {
        $failureType = "automation"
        $missingArtifacts.Add("OutputDirectoryEmpty")
        $notes.Add("Output directory exists but contains no files.")
    }
}

$statusFileExists = Test-Path -LiteralPath $statusCsvPath
if (-not $statusFileExists) {
    $failureType = "automation"
    $missingArtifacts.Add("Weekly_Run_Status.csv")
    $notes.Add("Status CSV is missing from the output directory.")
}

$latestStatus = $null
if ($statusFileExists) {
    $statusRows = @(Import-Csv -LiteralPath $statusCsvPath)
    if ($statusRows.Count -gt 0) {
        $latestStatus = $statusRows | Sort-Object { [datetime]::Parse($_.RunTimestamp) } | Select-Object -Last 1
        $latestStatusTimestamp = [datetime]::Parse($latestStatus.RunTimestamp)
        if ($latestStatusTimestamp -lt $cutoff) {
            $failureType = "stale_run"
            $missingArtifacts.Add("StatusStale")
            $notes.Add("Latest status entry is older than $FreshnessThresholdHours hours.")
        }

        if ($latestStatus.IlasStatus -eq "FAILED") {
            $failureType = "merge"
            $missingArtifacts.Add("IlasStatusFailed")
            $notes.Add("Latest status shows ILAS failed: $($latestStatus.IlasMessage)")
        }

        if ($latestStatus.IlasStatus -eq "WAITING_FOR_DATA") {
            $failureType = "merge"
            $missingArtifacts.Add("IlasWaitingForData")
            $notes.Add("Latest status shows ILAS data is still unavailable.")
        }
    }
    else {
        $failureType = "automation"
        $missingArtifacts.Add("StatusCsvEmpty")
        $notes.Add("Status CSV exists but contains no rows.")
    }
}

$vminFiles = @()
if (Test-Path -LiteralPath $OutputDirectory) {
    # Daily files only (Vmin_YYYYMMDD.csv): Vmin_health.csv and similar helper files have no lot column and broke the coverage check.
    $vminFiles = @(Get-ChildItem -LiteralPath $OutputDirectory -File -Filter "Vmin_*.csv" -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^Vmin_\d{8}\.csv$' })
}
$freshVmin = $false
$latestVmin = $null
if ($vminFiles.Count -gt 0) {
    $latestVmin = $vminFiles | Sort-Object LastWriteTime | Select-Object -Last 1
    $freshVmin = Test-FileIsFresh -File $latestVmin -Cutoff $cutoff
    if (-not $freshVmin) {
        $failureType = "automation"
        $missingArtifacts.Add("VminStale")
        $notes.Add("No fresh Vmin CSV exists in the output directory within the last $FreshnessThresholdHours hours.")
    }
}
else {
    $failureType = "automation"
    $missingArtifacts.Add("VminCsvMissing")
    $notes.Add("No Vmin CSV file exists in the output directory.")
}

$ilasDirectories = @()
if (Test-Path -LiteralPath $OutputDirectory) {
    $ilasDirectories = @(Get-ChildItem -LiteralPath $OutputDirectory -Directory -Filter "_ilas_weekly_*" -ErrorAction SilentlyContinue)
}
$freshIlas = $false
$latestIlasDir = $null
if ($ilasDirectories.Count -gt 0) {
    $latestIlasDir = $ilasDirectories | Sort-Object LastWriteTime | Select-Object -Last 1
    $freshIlas = Test-DirectoryIsFresh -Directory $latestIlasDir -Cutoff $cutoff
    if (-not $freshIlas) {
        $failureType = "automation"
        $missingArtifacts.Add("IlasDirectoryStale")
        $notes.Add("No fresh ILAS directory exists in the output directory within the last $FreshnessThresholdHours hours.")
    }
}
else {
    $failureType = "automation"
    $missingArtifacts.Add("IlasDirectoryMissing")
    $notes.Add("No _ilas_weekly_* directory exists in the output directory.")
}

$finalMergedCsvPath = $null
if ($latestStatus -and -not [string]::IsNullOrWhiteSpace($latestStatus.FinalOutputCsvPath)) {
    $finalMergedCsvPath = $latestStatus.FinalOutputCsvPath
    if (-not (Test-Path -LiteralPath $finalMergedCsvPath)) {
        $failureType = "merge"
        $missingArtifacts.Add("FinalMergedCsvMissing")
        $notes.Add("Final merged CSV path recorded in status is missing: $finalMergedCsvPath")
    }
}
else {
    $failureType = "merge"
    $missingArtifacts.Add("FinalMergedCsvMissing")
    $notes.Add("No final merged CSV path was recorded in the latest status row.")
}

# ---------------------------------------------------------------------------------------------
# Lot coverage check.
# AQUA loads lots from some sites (e.g. IDC, Y* lots) later than the 05:00 pull, so the daily Vmin
# file can silently miss lots that exist by midday. Run an independent AQUA pull with the exact
# daily-pull shape (scratch dir only, never the output share) and compare its kept lots with the
# latest Vmin_*.csv. Lots in AQUA but absent from the Vmin file => coverage_gap.
# Runs only when the freshness checks passed (otherwise the full recovery re-pulls anyway).
# ---------------------------------------------------------------------------------------------
$coverageMissingLots = @()
$coverageVerifyRawFile = ""
$coverageScratchDir = ""
if ($failureType -eq "SUCCESS" -and -not $SkipCoverageCheck -and $latestVmin) {
    try {
        $cachedAqua = Join-Path $env:LOCALAPPDATA "NVLAX\AquaCmdLine\AquaCmdLine.exe"
        $aquaToRun = if (Test-Path -LiteralPath $cachedAqua) { $cachedAqua } else { $AquaExe }
        $coverageScratchDir = Join-Path $env:TEMP ("nvlax_watchdog_coverage_{0}" -f $checkTime.ToString("yyyyMMdd_HHmmss"))
        New-Item -ItemType Directory -Force -Path $coverageScratchDir | Out-Null
        $coverageVerifyRawFile = Join-Path $coverageScratchDir "verify_raw.csv"

        $verifyArgs = [System.Collections.Generic.List[string]]::new()
        if ($LegacyBin100Only) {
            $verifyArgs.AddRange([string[]]@("-aquaserver", $AquaServer, "-reportpath", $ReportPath, "-outputfilename", $coverageVerifyRawFile))
        }
        else {
            $verifyArgs.AddRange([string[]]@("-aquaserver", $AquaServer, "-ReportConfig", $ReportConfigPath, "-outputfilename", $coverageVerifyRawFile))
        }
        if (-not [string]::IsNullOrWhiteSpace($ProgramPattern)) { $verifyArgs.AddRange([string[]]@("-programNames", $ProgramPattern)) }
        if ($LastNDaysTestStart -gt 0) { $verifyArgs.AddRange([string[]]@("-lastNDaysTestStart", [string]$LastNDaysTestStart)) }
        elseif ($LastNDaysTestEnd -gt 0) { $verifyArgs.AddRange([string[]]@("-lastNDaysTestEnd", [string]$LastNDaysTestEnd)) }
        if (-not [string]::IsNullOrWhiteSpace($Operations)) { $verifyArgs.AddRange([string[]]@("-operations", $Operations)) }
        $verifyArgs.AddRange([string[]]@("-dataSampling", [string]$AquaMaxRows))
        if (-not [string]::IsNullOrWhiteSpace($Operations)) { $verifyArgs.Add("-lotsfromfs") }

        Write-Host "Coverage check: running verification AQUA pull ($AquaServer)..."
        $verifyOut = & $aquaToRun @verifyArgs 2>&1
        if ($LASTEXITCODE -ne 0) { throw "Verification AQUA pull failed with exit code $LASTEXITCODE. Output: $([string]::Join(' ', @($verifyOut)))" }
        if (-not (Wait-StableFile -Path $coverageVerifyRawFile -TimeoutSeconds $AquaPullTimeoutSeconds -PollSeconds $AquaPullPollSeconds)) {
            throw "Verification AQUA output was not ready within $AquaPullTimeoutSeconds seconds."
        }

        $verifyLots = Get-KeptLotSummary -CsvPath $coverageVerifyRawFile -ApplyPullFilters
        $vminLots = Get-KeptLotSummary -CsvPath $latestVmin.FullName
        $coverageMissingLots = @($verifyLots.Keys | Where-Object { -not $vminLots.ContainsKey($_) } | Sort-Object)

        $bySite = @($verifyLots.GetEnumerator() | Group-Object { Get-SiteFromLot -Lot $_.Key -Facility $_.Value.Facility } |
            ForEach-Object {
                $missingHere = @($_.Group | Where-Object { -not $vminLots.ContainsKey($_.Key) }).Count
                "{0}: aqua_lots={1} missing={2}" -f $_.Name, $_.Count, $missingHere
            })
        $notes.Add("CoverageCheck: aqua_lots=$($verifyLots.Count) vmin_lots=$($vminLots.Count) missing=$($coverageMissingLots.Count) [$($bySite -join '; ')]")

        if ($coverageMissingLots.Count -gt 0) {
            $failureType = "coverage_gap"
            $missingArtifacts.Add("CoverageGap:$($coverageMissingLots.Count)lots")
            $notes.Add("Lots in AQUA but missing from $($latestVmin.Name): $($coverageMissingLots -join ',')")
        }
    }
    catch {
        # A failed verification must not mask a healthy 05:00 run; record it and continue.
        $notes.Add("CoverageCheckError: $($_.Exception.Message)")
        Write-Warning "Coverage check could not complete: $($_.Exception.Message)"
        $coverageVerifyRawFile = ""
    }
}

$failureClass = if ($failureType -eq "SUCCESS") { "SUCCESS" } else { $failureType }
$recoveryExecuted = $false
$recoveryResult = "NOT_RUN"
$recoveryMessage = ""

if ($failureType -ne "SUCCESS") {
    if (-not $DryRun -and -not $SkipRecovery) {
        $recoveryExecuted = $true

        $recoveryArgs = @{
            OutputDirectory        = $OutputDirectory
            ProgramPattern         = $ProgramPattern
            LastNDaysTestStart     = $LastNDaysTestStart
            LastNDaysTestEnd       = $LastNDaysTestEnd
            AquaPullTimeoutSeconds = $AquaPullTimeoutSeconds
            AquaPullPollSeconds    = $AquaPullPollSeconds
            IlasScriptPath         = $IlasScriptPath
            MergeScriptPath        = $MergeScriptPath
        }
        if ($failureType -eq "coverage_gap" -and -not [string]::IsNullOrWhiteSpace($coverageVerifyRawFile)) {
            # Reuse the verification pull as raw input: the pull script cleans it, runs ILAS + merge and rewrites today's
            # Vmin file; the wrapper then rebuilds the daily report. No second multi-minute AQUA pull needed.
            $recoveryTarget = $CoverageRecoveryScriptPath
            $recoveryArgs["RawInputFile"] = $coverageVerifyRawFile
            $recoveryMessage = "Triggered coverage recovery: $recoveryTarget (RawInputFile=$coverageVerifyRawFile)"
        }
        else {
            $recoveryTarget = $RecoveryScriptPath
            if (-not $LegacyBin100Only) {
                $recoveryArgs["ReportConfigPath"] = $ReportConfigPath
                $recoveryArgs["KeepBin14"] = $true
            }
            $recoveryMessage = "Triggered recovery script: $recoveryTarget"
        }

        try {
            & $recoveryTarget @recoveryArgs
            $recoveryResult = "SUCCESS"
        }
        catch {
            $recoveryResult = "FAILED"
            $recoveryMessage = $_.Exception.Message
            $notes.Add("Recovery trigger raised an exception: $recoveryMessage")
        }
    }
    else {
        $recoveryResult = "SKIPPED"
        $recoveryMessage = "DryRun or SkipRecovery set; no recovery script executed."
    }
}

if ($coverageScratchDir -and (Test-Path -LiteralPath $coverageScratchDir)) {
    Remove-Item -LiteralPath $coverageScratchDir -Recurse -Force -ErrorAction SilentlyContinue
}

# Site publish check (idempotent): publishes only when the site is behind a fresh report; skips when upstream is stale.
if (-not $SkipSitePublish -and -not $DryRun) {
    try {
        $ensureScript = Join-Path (Split-Path (Split-Path (Split-Path $scriptDir -Parent) -Parent) -Parent) "NVLAX_Parametric\09_stale_report_monitoring\tools\ensure_site_current.py"
        if (Test-Path -LiteralPath $ensureScript) {
            $env:PYTHONIOENCODING = "utf-8"
            $ErrorActionPreference = "Continue"
            $siteOut = @(& $Python $ensureScript 2>&1)
            $siteRc = $LASTEXITCODE
            $notes.Add("SitePublish: exit=$siteRc $($siteOut | Select-Object -Last 1)")
            if ($siteRc -ne 0) { Write-Warning "Site publish check exit $siteRc (0=current/published, 1=failed, 2=skipped: upstream stale or share unreachable)." }
        }
        else { $notes.Add("SitePublish: ensure_site_current.py not found: $ensureScript") }
    }
    catch { $notes.Add("SitePublishError: $($_.Exception.Message)") }
    finally { $ErrorActionPreference = "Stop" }
}

if (-not (Test-Path -Path $OutputDirectory)) {
    $notes.Add("Unable to write warning log because the output directory was missing.")
}
else {
    $warningLines = @(
        "NVLAX Daily Watchdog Check",
        "Time: $checkTime",
        "OutputDirectory: $OutputDirectory",
        "FailureClass: $failureClass",
        "FreshnessThresholdHours: $FreshnessThresholdHours",
        "StatusCsvPath: $statusCsvPath",
        "RecoveryScriptPath: $RecoveryScriptPath",
        "RecoveryExecuted: $recoveryExecuted",
        "RecoveryResult: $recoveryResult",
        "MissingArtifacts: $($missingArtifacts -join '; ')",
        "Notes: $($notes -join '; ')"
    )
    Add-Content -LiteralPath $watchdogWarningLog -Value ($warningLines -join [Environment]::NewLine) -Encoding UTF8
}

$auditRow = [pscustomobject]@{
    CheckTimestamp = $checkTime.ToString("yyyy-MM-dd HH:mm:ss zzz")
    Status = if ($failureType -eq "SUCCESS") { "SUCCESS" } else { "FAILURE" }
    FailureType = $failureClass
    OutputDirectory = $OutputDirectory
    FreshnessThresholdHours = $FreshnessThresholdHours
    StatusCsvPresent = $statusFileExists
    StatusCsvLastWriteTime = if ($statusFileExists) { (Get-Item -LiteralPath $statusCsvPath).LastWriteTime.ToString("yyyy-MM-dd HH:mm:ss zzz") } else { "" }
    LatestStatusRunTimestamp = if ($latestStatus) { $latestStatus.RunTimestamp } else { "" }
    LatestStatusIlasStatus = if ($latestStatus) { $latestStatus.IlasStatus } else { "" }
    VminCsvPresent = ($vminFiles.Count -gt 0)
    LatestVminCsv = if ($latestVmin) { $latestVmin.FullName } else { "" }
    LatestVminLastWriteTime = if ($latestVmin) { $latestVmin.LastWriteTime.ToString("yyyy-MM-dd HH:mm:ss zzz") } else { "" }
    IlasDirectoryPresent = ($ilasDirectories.Count -gt 0)
    LatestIlasDirectory = if ($latestIlasDir) { $latestIlasDir.FullName } else { "" }
    LatestIlasLastWriteTime = if ($latestIlasDir) { $latestIlasDir.LastWriteTime.ToString("yyyy-MM-dd HH:mm:ss zzz") } else { "" }
    FinalMergedCsvPresent = if ($finalMergedCsvPath) { (Test-Path -LiteralPath $finalMergedCsvPath) } else { $false }
    FinalMergedCsvPath = if ($finalMergedCsvPath) { $finalMergedCsvPath } else { "" }
    MissingArtifacts = ($missingArtifacts -join '; ')
    RecoveryTriggered = $recoveryExecuted
    RecoveryResult = $recoveryResult
    Notes = ($notes -join '; ')
}

if (Test-Path -LiteralPath $watchdogAuditCsv) {
    $auditRow | Export-Csv -LiteralPath $watchdogAuditCsv -Append -NoTypeInformation
}
else {
    $auditRow | Export-Csv -LiteralPath $watchdogAuditCsv -NoTypeInformation
}

Write-Host "NVLAX daily watchdog check complete."
Write-Host "Status: $($auditRow.Status)"
Write-Host "FailureType: $($auditRow.FailureType)"
Write-Host "Audit CSV: $watchdogAuditCsv"
Write-Host "Warning log: $watchdogWarningLog"

if ($failureType -ne "SUCCESS") {
    Write-Warning "NVLAX daily automation validation failed. Recovery executed: $recoveryExecuted. Result: $recoveryResult"
    exit 1
}

Write-Host "NVLAX daily automation validation passed."
exit 0
