param(
    [string]$SrcDir = 'R:\Products\WCL',
    [string]$OutDir = 'R:\Products\WCL\Analysis',
    [string]$Server = 'GER',
    [int]$TimeoutSec = 3600
)
$ErrorActionPreference = 'Stop'
$exe = "\\HASAPP3301.ger.corp.intel.com\Installer\AquaHbase\AquaCMDClient\Client\AquaCmdLine.exe"
$stamp = Get-Date -Format 'yyyyMMdd'
$workDir = $PSScriptRoot
$prefix = 'BSAT_UPS2_POR_PTL_NVL WCLU'

$paramsRaw = Get-Content -LiteralPath (Join-Path $SrcDir "$prefix`_Parameters.txt") -Raw
$ppIdx = $paramsRaw.IndexOf('####################' + [Environment]::NewLine + '@ Post Processing Definition')
if ($ppIdx -lt 0) { $m = [regex]::Match($paramsRaw, '#{20}\r?\n@ Post Processing Definition'); $ppIdx = $m.Index }
$paramsBody = $paramsRaw.Substring(0, $ppIdx)
$ppBlock = $paramsRaw.Substring($ppIdx)

$scenarios = @(
    @{ Name = '6248_30d';        Days = 30; Ops = @('6248');       Program = 'WCLU204A1H50*' },
    @{ Name = '6248_90d';        Days = 90; Ops = @('6248');       Program = 'WCLU204A1H50*' },
    @{ Name = 'allclasshot_30d'; Days = 30; Ops = @('6248', '7820'); Program = 'WCLU204A1H50*' },
    @{ Name = 'allclasshot_90d'; Days = 90; Ops = @('6248', '7820'); Program = 'WCLU204A1H50*' },
    @{ Name = 'wide_WCLU_6248_30d'; Days = 30; Ops = @('6248');   Program = 'WCLU*' }
)

function New-Config($sc) {
    $opsClause = ($sc.Ops | ForEach-Object { "$_|CLASSHOT" }) -join ', '
    # Replace exact PCD rail String entries 60-67 with one wildcard String entry.
    $wildcardAdded = $false
    $bodyLines = New-Object System.Collections.Generic.List[string]
    foreach ($line in ($paramsBody -split "\r?\n")) {
        if ($line -match '^\s*@@ "(?:60|61|62|63|64|65|66|67)\|IP_CD::PTH_POWER_PCD::') {
            if (-not $wildcardAdded) {
                $bodyLines.Add("`t@@ `"60|*PCDMIN_PGMTRIGDC_PGOFF*`" : Operations = $opsClause; ")
                $wildcardAdded = $true
            }
        } else {
            $bodyLines.Add($line)
        }
    }
    $body = [string]::Join("`n", $bodyLines)
    $opLines = ($sc.Ops | ForEach-Object { "`t`t = $_, = CLASSHOT" }) -join "`r`n"
    $header = @"
@ Report : WCLU_UPSVF_POR_PCD_SICC

####################
@ FilterSet : WCLU_UPSVF_POR_PCD_SICC_FilterSet
####################

@ Domain : PostAssembly
@ Apply all to Parameter : NO
@ Attributes : 
	@@ ProgramName :
		 = $($sc.Program)
	;
	@@ Operation :
$opLines
	;
	@@ LastNDaysTestStartDateTime :
		 = $($sc.Days)
	;

"@
    $body = [regex]::Replace($body, '^\s*####################\r?\n@ Parameters :', "####################`r`n@ Parameters :")
    $fmt = @"
####################
@ Report Format
####################

@ Data Tracking Level : Units
@ Format : Split
@ Report Output Format : Csv
@ Naming Convention : Test Name
@ Columns Order : Type = Original;
@ Pivot SSID : NO
@ Chunk Files : NO
@ Stack Session Data : NO
@ Drop Original Unparsed Column : NO


"@
    return $header + "`r`n" + $body.TrimStart() + $fmt + $ppBlock
}

$status = [ordered]@{ Success = $false; Scenario = $null; Rows = 0; Units = 0; Lots = 0; Csv = $null; Config = $null; Attempts = @(); ParamColumns = @(); EmptyParamColumns = @() }

foreach ($sc in $scenarios) {
    $cfgPath = Join-Path $workDir "WCLU_UPSVF_POR_PCD_SICC_$($sc.Name)_ReportConfig.txt"
    $csv = Join-Path $OutDir "WCLU_UPSVF_POR_PCD_SICC_$($sc.Name)_$stamp.csv"
    Set-Content -LiteralPath $cfgPath -Value (New-Config $sc) -Encoding utf8
    if (Test-Path -LiteralPath $csv) { Remove-Item -LiteralPath $csv -Force }
    Write-Host "=== Scenario $($sc.Name) ==="
    $job = Start-Job -ScriptBlock {
        param($exe, $server, $cfg, $out)
        & $exe -aquaserver $server -ReportConfig $cfg -outputfilename $out 2>&1 | Out-String
        "EXIT=$LASTEXITCODE"
    } -ArgumentList $exe, $Server, $cfgPath, $csv
    $done = Wait-Job $job -Timeout $TimeoutSec
    $att = [ordered]@{ Scenario = $sc.Name; Config = $cfgPath; Log = $null; Rows = 0 }
    if (-not $done) {
        Stop-Job $job; $att.Log = 'TIMEOUT'
        Remove-Job $job -Force
    } else {
        $att.Log = (Receive-Job $job) -join "`n"
        Remove-Job $job -Force
    }
    Write-Host $att.Log
    if (Test-Path -LiteralPath $csv) {
        $rows = Import-Csv -LiteralPath $csv
        $att.Rows = @($rows).Count
        if ($att.Rows -gt 0) {
            $cols = $rows[0].PSObject.Properties.Name
            $vidCol = $cols | Where-Object { $_ -match '^(Visual ?ID|VISUAL_ID|VID)$' } | Select-Object -First 1
            $lotCol = $cols | Where-Object { $_ -match '^(Lot|LOT|Lot_CLASSHOT)$' } | Select-Object -First 1
            $pc = @($cols | Where-Object { $_ -like '*PCDMIN_PGMTRIGDC_PGOFF*' })
            $emptyPc = @($pc | Where-Object { $c = $_; -not ($rows | Where-Object { $null -ne $_.$c -and $_.$c.ToString().Trim() } | Select-Object -First 1) })
            $populatedPc = @($pc | Where-Object { $_ -notin $emptyPc })
            if ($populatedPc.Count -gt 0) {
                $status.Success = $true; $status.Scenario = $sc.Name; $status.Rows = $att.Rows
                $status.Csv = $csv; $status.Config = $cfgPath
                $status.Units = if ($vidCol) { @($rows | Select-Object -ExpandProperty $vidCol -Unique).Count } else { -1 }
                $status.Lots = if ($lotCol) { @($rows | Select-Object -ExpandProperty $lotCol -Unique).Count } else { -1 }
                $status.ParamColumns = $populatedPc
                $status.EmptyParamColumns = $emptyPc
                $status.Attempts += [pscustomobject]$att
                break
            }
            $status.ParamColumns = $pc
            $status.EmptyParamColumns = $emptyPc
        }
    }
    $status.Attempts += [pscustomobject]$att
}
$status | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $workDir 'pull_status.json') -Encoding utf8
$status | ConvertTo-Json -Depth 5
