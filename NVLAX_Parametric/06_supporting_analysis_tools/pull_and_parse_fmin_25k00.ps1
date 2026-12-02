#requires -Version 5.1
<#
.SYNOPSIS
One-off FMIN-search Vmin pull + parse for NVLAX 25K00 (NVLAX62A0H25K0), standalone from the production ILAS pipeline.

.DESCRIPTION
FMIN-search test instances carry a "FMINX<domain>" marker in their name, e.g.:
  IPC::ARR_ATOM_CXX::ARR_ATOM_VMIN_K_FMINXAT_HITO_VCCIA_FMIN_0400_COMBINED
  IPC::ARR_CCF_CXX::LSA_CCF_VMIN_K_FMINXCCF_X_X_X_1200_CBOA
  IPC::ARR_CCF_CXX::XSA_CCF_VMIN_K_FMINXCCF_X_X_X_1200_ALL
Like the production "_VMIN_" family, each FMINX base test has a "_VMINFWCFG" companion row whose
value (e.g. "CCF0@F1:1:1.200" or "AT3@F1:1:1.200_AT2@F1:1:1.200_AT1@F1:1:1.200_AT0@F1:1:1.200")
is the authoritative source of Domain(+core index), positionally aligned with the pipe/underscore
-delimited Vmin result value. This script reuses that exact parsing convention (copied from
Scripts/parametric-analysis/ilas/aqua_nvlax_ilas_vmin_analysis.ps1 / NVLAX_Parametric/
01_daily_pull_ups_ilas/aqua_nvlax_ilas_vmin_analysis.ps1 -- reference only, not modified or called)
so the resulting Domain tokens (e.g. AT0, CCF0, SAN0) line up exactly with the existing
"ILAS_<Domain>_F1_..." columns in NVLAX62A0H25K0.csv.

Several FMIN-search test instances can target the same domain with different patterns (e.g. CBOA
vs ALL for domain CCF0, or COMBINED/LSA_ROM/SSA_L2DATA for domain AT). For each unit+domain, the
MAX Vmin across all matching instances is kept, and the winning instance's full test name
("_Setter") plus its derived pattern token ("_Pattern") are recorded alongside it -- mirroring the
production ILAS Setter/LP columns -- so the Vmin limiter instance and pattern are always
identifiable.

Output columns are prefixed "FMINSRCH_<Domain>_*" (Domain already includes the core index, e.g.
FMINSRCH_CCF0_Vmin) so they can never collide with the existing "ILAS_<Domain>_FMIN_Freq..._*"
columns (the different, already-captured, digit-coded FMIN corner that a subset of FMINX tests
also happens to match in the production parser).

This script does not modify, call, or depend on the production ILAS script. It is a standalone
one-off tool for the 25K00 FMIN-vs-F1 comparison.

.PARAMETER ReferenceCsv
Path to the By-Class-TP-final CSV whose VISUAL_ID/LOTFROMFS population defines "all units" to pull
and whose LOTFROMFS values are used to scope the AQUA pull. Defaults to the 25K00 TP file.

.PARAMETER RawInputFile
Optional path to an already-pulled raw AQUA CSV (stacked TEST_NAME/TEST_RESULT). If supplied, no
AQUA pull is performed.

.PARAMETER OutputDirectory
Where the FMIN summary/detail CSVs and (if pulled) the raw AQUA CSV are written. Defaults to a
scratch folder under %TEMP%, never the production Weekly data pull folders.
#>

param(
    [string]$ReferenceCsv = "R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final\NVLAX62A0H25K0.csv",
    [string]$AquaExe = "\\ger.corp.intel.com\ec\proj\ha\stav\DIS_Downloads\AquaHbase\AquaCMDClient\Client\AquaCmdLine.exe",
    [string]$AquaServer = "GER",
    [string]$IlasReportPath = "hmarkovi\ILAS_VMIN_DTS",
    [string]$Operations = "6248",
    [string]$OpergroupFilter = "",
    [string]$OutputDirectory = (Join-Path $env:TEMP "fmin_analysis_25k00"),
    [string]$RawInputFile = "",
    [int]$AquaPullTimeoutSeconds = 3600,
    [int]$AquaPullPollSeconds = 15,
    [double]$MinValidVmin = 0.2,
    [double]$MaxValidVmin = 2.0
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Resolve-AquaExePathForAutomation {
    param([Parameter(Mandatory = $true)][string]$SourceAquaExePath)

    $cacheDir = Join-Path $env:LOCALAPPDATA "NVLAX\AquaCmdLine"
    $cachedExe = Join-Path $cacheDir "AquaCmdLine.exe"

    if (-not (Test-Path -LiteralPath $cacheDir)) {
        New-Item -Path $cacheDir -ItemType Directory -Force | Out-Null
    }

    $needsCopy = -not (Test-Path -LiteralPath $cachedExe)
    if (-not $needsCopy) {
        try {
            $sourceInfo = Get-Item -LiteralPath $SourceAquaExePath -ErrorAction Stop
            $cachedInfo = Get-Item -LiteralPath $cachedExe -ErrorAction Stop
            if ($sourceInfo.LastWriteTime -gt $cachedInfo.LastWriteTime) { $needsCopy = $true }
        }
        catch {
            return $cachedExe
        }
    }

    if ($needsCopy) {
        if (-not (Test-Path -LiteralPath $SourceAquaExePath)) {
            throw "Aqua executable not found: $SourceAquaExePath"
        }
        Copy-Item -LiteralPath $SourceAquaExePath -Destination $cachedExe -Force | Out-Null
        Unblock-File -LiteralPath $cachedExe -ErrorAction SilentlyContinue
    }

    return $cachedExe
}

function Wait-ForFileReady {
    param(
        [string]$Path,
        [int]$TimeoutSeconds = 3600,
        [int]$PollSeconds = 15,
        [int]$StableChecks = 2
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $lastLength = -1
    $stableCount = 0
    while ((Get-Date) -lt $deadline) {
        if (Test-Path -LiteralPath $Path) {
            $currentLength = (Get-Item -LiteralPath $Path).Length
            if ($currentLength -gt 0 -and $currentLength -eq $lastLength) {
                $stableCount++
                if ($stableCount -ge $StableChecks) { return $true }
            }
            else {
                $stableCount = 0
                $lastLength = $currentLength
            }
        }
        Start-Sleep -Seconds $PollSeconds
    }
    return $false
}

function Assert-NonEmptyFile {
    param([string]$Path, [string]$Label)
    if (-not (Test-Path -LiteralPath $Path)) { throw "${Label}: file not found: $Path" }
    if ((Get-Item -LiteralPath $Path).Length -le 0) { throw "${Label}: file is empty: $Path" }
}

function Get-FirstExistingColumnName {
    param([string[]]$CandidateNames, [string[]]$AvailableNames)
    foreach ($candidate in $CandidateNames) {
        if ($AvailableNames -contains $candidate) { return $candidate }
    }
    return $null
}

# --- The following three functions are copied verbatim (unmodified logic) from the production
# --- ILAS parser (aqua_nvlax_ilas_vmin_analysis.ps1) so FMIN-search Domain/Vmin/DTS parsing stays
# --- byte-for-byte consistent with how the real ILAS_<Domain>_F1_* columns were derived.

function Parse-VminFwCfg {
    param([string]$CfgValue)
    $result = @()
    if ([string]::IsNullOrWhiteSpace($CfgValue)) { return $result }

    foreach ($entry in ($CfgValue -split "_")) {
        if ([string]::IsNullOrWhiteSpace($entry)) { continue }
        $atParts = $entry -split "@", 2
        $domain = $atParts[0].Trim()
        $corner = ""
        $flow = ""
        $freqGHz = ""
        if ($atParts.Count -gt 1) {
            $colonParts = $atParts[1] -split ":", 3
            if ($colonParts.Count -ge 1) { $corner = $colonParts[0].Trim() }
            if ($colonParts.Count -ge 2) { $flow = $colonParts[1].Trim() }
            if ($colonParts.Count -ge 3) { $freqGHz = $colonParts[2].Trim() }
        }
        $result += [pscustomobject]@{
            Domain     = $domain
            FreqCorner = $corner
            Flow       = $flow
            FreqGHz    = $freqGHz
        }
    }

    return $result
}

function Get-MaxDts {
    param([string]$DtsValue)
    if ([string]::IsNullOrWhiteSpace($DtsValue)) { return $null }
    $maxTemp = $null
    foreach ($sensor in ($DtsValue -split "\|")) {
        $parts = $sensor.Trim() -split ":", 2
        if ($parts.Count -lt 2) { continue }
        $tempVal = 0.0
        if ([double]::TryParse($parts[1].Trim(), [System.Globalization.NumberStyles]::Any, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$tempVal)) {
            if ($null -eq $maxTemp -or $tempVal -gt $maxTemp) { $maxTemp = $tempVal }
        }
    }
    return $maxTemp
}

function Parse-PerCoreVminValues {
    param(
        [string]$VminRaw,
        [double]$MinValue = 0.2,
        [double]$MaxValue = 2.0
    )

    if ([string]::IsNullOrWhiteSpace($VminRaw)) { return @() }

    if ($VminRaw -notmatch "\|" -and $VminRaw -notmatch "_") {
        $single = 0.0
        if ([double]::TryParse($VminRaw.Trim(), [System.Globalization.NumberStyles]::Any, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$single) -and $single -ge $MinValue -and $single -le $MaxValue) {
            return @($single)
        }
        return @()
    }

    $pipeSegments = @($VminRaw -split "\|")
    if ($pipeSegments.Count -eq 0) { return @() }
    $primarySegment = [string]$pipeSegments[0]
    if ($null -eq $primarySegment) { return @() }
    $primarySegment = $primarySegment.Trim()
    if ([string]::IsNullOrWhiteSpace($primarySegment)) { return @() }

    $result = @()
    foreach ($part in ($primarySegment -split "_")) {
        $val = 0.0
        if ([double]::TryParse($part.Trim(), [System.Globalization.NumberStyles]::Any, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$val) -and $val -ge $MinValue -and $val -le $MaxValue) {
            $result += $val
        }
        else {
            $result += $null
        }
    }

    return $result
}

function Get-FminPatternFromTestName {
    # Pattern = everything after the LAST frequency-code/placeholder token ("0400", "1200", "X", ...)
    # in the short test name, e.g.:
    #   ARR_ATOM_VMIN_K_FMINXAT_HITO_VCCIA_FMIN_0400_LSA_ROM        -> "LSA_ROM"
    #   LSA_CCF_VMIN_K_FMINXCCF_X_X_X_1200_CBOA                     -> "CBOA"
    #   SBFT_CORE_VMIN_K_FMINXCR_X_CR_FMIN_0400_MLC_LS              -> "MLC_LS"
    # Falls back to the last underscore token if no such marker is found.
    param([string]$TestName)
    $shortName = ($TestName -split "::")[-1]
    $fields = @($shortName -split "_")
    if ($fields.Count -eq 0) { return $shortName }

    $lastMarkerIndex = -1
    for ($i = 0; $i -lt $fields.Count; $i++) {
        if ($fields[$i] -match '^(?:\d{3,4}|X)$') { $lastMarkerIndex = $i }
    }

    if ($lastMarkerIndex -ge 0 -and $lastMarkerIndex -lt ($fields.Count - 1)) {
        return ($fields[($lastMarkerIndex + 1)..($fields.Count - 1)] -join "_")
    }

    return $fields[-1]
}

Write-Host "=== FMIN-search pull/parse for 25K00 ==="

if (-not (Test-Path -LiteralPath $OutputDirectory)) {
    New-Item -Path $OutputDirectory -ItemType Directory -Force | Out-Null
}

# Resolve the lot population to scope the AQUA pull: all lots backing the 25K00 reference CSV.
Assert-NonEmptyFile -Path $ReferenceCsv -Label "ReferenceCsv"
$referenceRows = @(Import-Csv -LiteralPath $ReferenceCsv)
if ($referenceRows.Count -eq 0) { throw "ReferenceCsv has no rows: $ReferenceCsv" }

$refCols = $referenceRows[0].PSObject.Properties.Name
$refVidCol = Get-FirstExistingColumnName -CandidateNames @("VISUAL_ID", "Visual ID", "VisualId", "VISUALID", "VID") -AvailableNames $refCols
$refLotCol = Get-FirstExistingColumnName -CandidateNames @("LOTFROMFS", "LotFromFs", "LOT", "Lot") -AvailableNames $refCols
if (-not $refVidCol) { throw "Could not find Visual ID column in ReferenceCsv." }
if (-not $refLotCol) { throw "Could not find LOTFROMFS column in ReferenceCsv." }

$refKeySet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
$refLotSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
foreach ($row in $referenceRows) {
    $vid = [string]$row.$refVidCol
    $lot = [string]$row.$refLotCol
    if ([string]::IsNullOrWhiteSpace($vid) -or [string]::IsNullOrWhiteSpace($lot)) { continue }
    [void]$refKeySet.Add(("{0}||{1}" -f $vid.Trim(), $lot.Trim()))
    [void]$refLotSet.Add($lot.Trim())
}
Write-Host ("Reference population: {0} units across {1} lots." -f $refKeySet.Count, $refLotSet.Count)

$tempRawFile = ""
$pulledRawInThisRun = $false
$sourceRawFile = $RawInputFile

if ([string]::IsNullOrWhiteSpace($sourceRawFile)) {
    $cachedExe = Resolve-AquaExePathForAutomation -SourceAquaExePath $AquaExe
    $tempRawFile = Join-Path $OutputDirectory "ilas_raw_fmin_pull.csv"

    $aquaArgs = @(
        "-aquaserver", $AquaServer,
        "-reportpath", $IlasReportPath,
        "-outputfilename", $tempRawFile,
        "-operations", $Operations,
        "-lots", ($refLotSet -join ",")
    )

    Write-Host ("Running AQUA pull: {0}" -f ($aquaArgs -join " "))
    & $cachedExe @aquaArgs

    Write-Host "Waiting for AQUA output file to be ready..."
    $isReady = Wait-ForFileReady -Path $tempRawFile -TimeoutSeconds $AquaPullTimeoutSeconds -PollSeconds $AquaPullPollSeconds
    if (-not $isReady) { throw "AQUA output was not ready within $AquaPullTimeoutSeconds seconds: $tempRawFile" }
    Assert-NonEmptyFile -Path $tempRawFile -Label "AQUA raw output"

    $sourceRawFile = $tempRawFile
    $pulledRawInThisRun = $true
    Write-Host "AQUA pull complete: $sourceRawFile"
}

$rawRows = @(Import-Csv -LiteralPath $sourceRawFile)
if ($rawRows.Count -eq 0) { throw "Raw ILAS file is empty: $sourceRawFile" }
Write-Host ("Loaded {0} raw rows." -f $rawRows.Count)

$allColumns = $rawRows[0].PSObject.Properties.Name
$visualIdColumn = Get-FirstExistingColumnName -CandidateNames @("Visual ID", "VISUAL_ID", "VisualId", "VISUALID", "VID") -AvailableNames $allColumns
$lotColumn = Get-FirstExistingColumnName -CandidateNames @("LOTFROMFS", "LotFromFs", "LOT", "Lot", "SortLot", "SORT_LOT", "LATO_LOT") -AvailableNames $allColumns
$testNameColumn = Get-FirstExistingColumnName -CandidateNames @("TEST_NAME", "Test Name", "TESTNAME", "TestName") -AvailableNames $allColumns
$resultColumn = Get-FirstExistingColumnName -CandidateNames @("TEST_RESULT", "Test Result", "RESULT", "VALUE") -AvailableNames $allColumns
$opergroupColumn = Get-FirstExistingColumnName -CandidateNames @("OPERGROUP", "Opergroup", "OPGROUP", "OpGroup") -AvailableNames $allColumns

if (-not $visualIdColumn) { throw "Could not find Visual ID column in raw data." }
if (-not $lotColumn) { throw "Could not find lot column in raw data." }
if (-not $testNameColumn -or -not $resultColumn) { throw "Could not find TEST_NAME/TEST_RESULT columns in raw data." }

if ($opergroupColumn -and -not [string]::IsNullOrWhiteSpace($OpergroupFilter)) {
    $before = $rawRows.Count
    $target = $OpergroupFilter.Trim().ToUpperInvariant()
    $rawRows = @($rawRows | Where-Object { ([string]$_.$opergroupColumn).Trim().ToUpperInvariant() -eq $target })
    Write-Host ("Filtered by OPERGROUP={0}: {1} -> {2}" -f $OpergroupFilter, $before, $rawRows.Count)
}

# Scope to exactly the 25K00 reference population (VisualID+Lot).
$before = $rawRows.Count
$rawRows = @($rawRows | Where-Object {
        $vid = [string]$_.$visualIdColumn
        $lot = [string]$_.$lotColumn
        if ([string]::IsNullOrWhiteSpace($vid) -or [string]::IsNullOrWhiteSpace($lot)) { return $false }
        return $refKeySet.Contains(("{0}||{1}" -f $vid.Trim(), $lot.Trim()))
    })
Write-Host ("Filtered to 25K00 reference population: {0} -> {1}" -f $before, $rawRows.Count)
if ($rawRows.Count -eq 0) { throw "No raw rows remain after scoping to the 25K00 reference population." }

# FMIN-search gate: test name contains the "FMINX<domain>" search-type marker (FMIN immediately
# followed by X, then a domain abbreviation), e.g. FMINXSN, FMINXCCF. This is the hallmark of the
# FMIN-search family.
$before = $rawRows.Count
$rawRows = @($rawRows | Where-Object {
        $tn = [string]$_.$testNameColumn
        return ($tn -match "FMINX[A-Za-z0-9]+")
    })
Write-Host ("Filtered to FMIN-search rows (contains FMINX<domain> marker): {0} -> {1}" -f $before, $rawRows.Count)
if ($rawRows.Count -eq 0) { throw "No FMIN-search rows found for the 25K00 reference population." }

# Exclude metadata suffix rows (_it/_scrb), same convention as the production ILAS parser.
$before = $rawRows.Count
$rawRows = @($rawRows | Where-Object {
        $tn = ([string]$_.$testNameColumn).ToLowerInvariant()
        return -not ($tn.EndsWith("_it") -or $tn.EndsWith("_scrb"))
    })
Write-Host ("Filtered test-name suffix (_it/_scrb): {0} -> {1}" -f $before, $rawRows.Count)

$distinctTestNames = $rawRows | Select-Object -ExpandProperty $testNameColumn -Unique
Write-Host ("Distinct FMIN-search TEST_NAME values (incl. companions): {0}" -f $distinctTestNames.Count)

# Group companion rows by (VisualID, Lot, base test): Base / CFG(_VMINFWCFG) / DTS(_DTS) / LP(_LP).
$testLookup = @{}
foreach ($row in $rawRows) {
    $visualId = [string]$row.$visualIdColumn
    $lotFromFs = [string]$row.$lotColumn
    $testName = [string]$row.$testNameColumn
    $result = [string]$row.$resultColumn
    if ([string]::IsNullOrWhiteSpace($visualId) -or [string]::IsNullOrWhiteSpace($lotFromFs) -or [string]::IsNullOrWhiteSpace($testName)) { continue }

    $upperTest = $testName.ToUpperInvariant()
    $kind = "Base"
    $base = $testName
    if ($upperTest.EndsWith("_DTS")) {
        $kind = "DTS"
        $base = $testName.Substring(0, $testName.Length - 4)
    }
    elseif ($upperTest.EndsWith("_VMINFWCFG")) {
        $kind = "CFG"
        $base = $testName.Substring(0, $testName.Length - 10)
    }
    elseif ($upperTest.EndsWith("_LP")) {
        $kind = "LP"
        $base = $testName.Substring(0, $testName.Length - 3)
    }

    $key = "{0}||{1}||{2}" -f $visualId, $lotFromFs, $base
    if (-not $testLookup.ContainsKey($key)) {
        $testLookup[$key] = [ordered]@{
            VisualID  = $visualId
            LotFromFs = $lotFromFs
            BaseTest  = $base
            VminRaw   = ""
            CfgRaw    = ""
            DtsRaw    = ""
            LpRaw     = ""
        }
    }
    switch ($kind) {
        "Base" { if (-not [string]::IsNullOrWhiteSpace($result)) { $testLookup[$key].VminRaw = $result } }
        "CFG" { if (-not [string]::IsNullOrWhiteSpace($result)) { $testLookup[$key].CfgRaw = $result } }
        "DTS" { if (-not [string]::IsNullOrWhiteSpace($result)) { $testLookup[$key].DtsRaw = $result } }
        "LP" { if (-not [string]::IsNullOrWhiteSpace($result)) { $testLookup[$key].LpRaw = $result } }
    }
}

# Build per-core detail records: Domain (incl. core index, e.g. "CCF0","AT3","SAN0") comes from the
# VMINFWCFG companion, positionally aligned with the pipe/underscore-delimited Vmin result value --
# identical convention to the production ILAS parser's Build-DetailRecordsFromStackedRows.
$records = New-Object System.Collections.Generic.List[object]
$skippedNoCfg = 0
$skippedNoVmin = 0

foreach ($item in $testLookup.Values) {
    if ([string]::IsNullOrWhiteSpace($item.VminRaw)) { $skippedNoVmin++; continue }
    if ([string]::IsNullOrWhiteSpace($item.CfgRaw)) { $skippedNoCfg++; continue }

    $cfgList = @(Parse-VminFwCfg -CfgValue $item.CfgRaw)
    if ($cfgList.Count -eq 0) { continue }
    $maxDts = Get-MaxDts -DtsValue $item.DtsRaw
    $vminValues = @(Parse-PerCoreVminValues -VminRaw $item.VminRaw -MinValue $MinValidVmin -MaxValue $MaxValidVmin)
    $pattern = Get-FminPatternFromTestName -TestName $item.BaseTest

    $pairCount = [Math]::Min($cfgList.Count, $vminValues.Count)
    for ($idx = 0; $idx -lt $pairCount; $idx++) {
        $v = $vminValues[$idx]
        if ($null -eq $v) { continue }

        $domain = $cfgList[$idx].Domain
        if ([string]::IsNullOrWhiteSpace($domain)) { continue }

        $records.Add([pscustomobject]@{
                VisualID       = $item.VisualID
                LotFromFs      = $item.LotFromFs
                TestName       = $item.BaseTest
                Domain         = $domain.ToUpperInvariant()
                Pattern        = $pattern
                Vmin           = $v
                LimiterPattern = $item.LpRaw
                MaxDTS_C       = if ($null -ne $maxDts) { $maxDts } else { "" }
            })
    }
}

Write-Host ("Built {0} FMIN-search detail records (skipped {1} with no Vmin result, {2} with no VMINFWCFG companion)." -f $records.Count, $skippedNoVmin, $skippedNoCfg)
if ($records.Count -eq 0) { throw "No FMIN-search detail records produced after parsing." }

# Keep the max Vmin per (VisualID, Lot, Domain) when more than one FMIN-search test instance maps
# to the same domain for a unit (e.g. CBOA vs ALL pattern variants), mirroring the production
# parser's tie-break order (LP present, then DTS present) when Vmin values are equal.
$maxLookup = @{}
foreach ($rec in $records) {
    $k = "{0}||{1}||{2}" -f $rec.VisualID, $rec.LotFromFs, $rec.Domain
    if (-not $maxLookup.ContainsKey($k)) { $maxLookup[$k] = $rec; continue }
    $current = $maxLookup[$k]
    if ($rec.Vmin -gt $current.Vmin) { $maxLookup[$k] = $rec; continue }
    if ($rec.Vmin -eq $current.Vmin) {
        $recHasLp = -not [string]::IsNullOrWhiteSpace([string]$rec.LimiterPattern)
        $curHasLp = -not [string]::IsNullOrWhiteSpace([string]$current.LimiterPattern)
        if ($recHasLp -and -not $curHasLp) { $maxLookup[$k] = $rec; continue }
        $recHasDts = -not [string]::IsNullOrWhiteSpace([string]$rec.MaxDTS_C)
        $curHasDts = -not [string]::IsNullOrWhiteSpace([string]$current.MaxDTS_C)
        if ($recHasDts -and -not $curHasDts) { $maxLookup[$k] = $rec }
    }
}

$uniqueVisualLots = New-Object 'System.Collections.Generic.SortedSet[string]'
$uniqueDomains = New-Object 'System.Collections.Generic.SortedSet[string]'
foreach ($rec in $maxLookup.Values) {
    [void]$uniqueVisualLots.Add(("{0}||{1}" -f $rec.VisualID, $rec.LotFromFs))
    [void]$uniqueDomains.Add($rec.Domain)
}

$finalRows = New-Object System.Collections.Generic.List[object]
foreach ($visualLot in $uniqueVisualLots) {
    $idParts = $visualLot -split "\|\|", 2
    $vid = $idParts[0]
    $lot = $idParts[1]
    $rowData = [ordered]@{ VisualID = $vid; LotFromFs = $lot }

    foreach ($domain in $uniqueDomains) {
        $lookupKey = "{0}||{1}||{2}" -f $vid, $lot, $domain
        $prefix = "FMINSRCH_{0}" -f $domain
        if ($maxLookup.ContainsKey($lookupKey)) {
            $rec = $maxLookup[$lookupKey]
            $rowData["${prefix}_Vmin"] = $rec.Vmin
            $rowData["${prefix}_Setter"] = $rec.TestName
            $rowData["${prefix}_Pattern"] = $rec.Pattern
            $rowData["${prefix}_MaxDTS_C"] = $rec.MaxDTS_C
            $rowData["${prefix}_LP"] = $rec.LimiterPattern
        }
        else {
            $rowData["${prefix}_Vmin"] = ""
            $rowData["${prefix}_Setter"] = ""
            $rowData["${prefix}_Pattern"] = ""
            $rowData["${prefix}_MaxDTS_C"] = ""
            $rowData["${prefix}_LP"] = ""
        }
    }
    $finalRows.Add([pscustomobject]$rowData)
}

$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$detailCsv = Join-Path $OutputDirectory ("FMIN_Vmin_Detail_25K00_{0}.csv" -f $timestamp)
$summaryCsv = Join-Path $OutputDirectory ("FMIN_Vmin_Summary_25K00_{0}.csv" -f $timestamp)

$finalRows | Export-Csv -LiteralPath $summaryCsv -NoTypeInformation
Assert-NonEmptyFile -Path $summaryCsv -Label "FMIN summary CSV"

$records | Export-Csv -LiteralPath $detailCsv -NoTypeInformation
Assert-NonEmptyFile -Path $detailCsv -Label "FMIN detail CSV"

Write-Host ""
Write-Host ("Detail CSV  : {0}" -f $detailCsv)
Write-Host ("Summary CSV : {0}" -f $summaryCsv)
Write-Host ("Units       : {0}" -f $uniqueVisualLots.Count)
Write-Host ("Domains     : {0}" -f ($uniqueDomains -join ", "))
Write-Host ("Detail rows : {0}" -f $records.Count)

if ($pulledRawInThisRun -and $tempRawFile -ne "" -and (Test-Path -LiteralPath $tempRawFile)) {
    Write-Host ("Raw pull retained at: {0}" -f $tempRawFile)
}
