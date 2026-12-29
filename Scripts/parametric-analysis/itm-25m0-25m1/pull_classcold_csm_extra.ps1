# Classcold (CSM, -5C) ILAS pull for cohort VIDs with CSM data in the weekly files.
# Batches of 100 VIDs; each raw batch is filtered to OPERGROUP=6248_CSM (chunked) and then deleted.
$R   = 'R:\Products\NVL\NVL-AX\Analysis\ITM_25M0_25M1\run_20261226'
$exe = '\\HASAPP3301.ger.corp.intel.com\Installer\AquaHbase\AquaCMDClient\Client\AquaCmdLine.exe'
$all = Get-Content "$R\cohort\cohort_visual_ids_CSM_session_extra.txt" | Where-Object { $_.Trim() }
$bs  = 100
$rawDir = "$R\classcold\raw_batches"; New-Item -ItemType Directory -Force $rawDir | Out-Null
$n = [math]::Ceiling($all.Count / $bs)
for ($i = 0; $i -lt $n; $i++) {
    $tag  = '{0:D2}' -f $i
    $filt = "$R\classcold\csm_extra_batch_$tag.csv"
    if (Test-Path $filt) { "batch $tag already done"; continue }
    $ids = $all[($i*$bs)..([math]::Min(($i+1)*$bs, $all.Count)-1)]
    $v   = $ids -join ','
    $raw = "$rawDir\rawx_$tag.csv"
    if (Test-Path $raw) { Remove-Item $raw }
    "batch $tag : $($ids.Count) VIDs, arg length $($v.Length)"
    $j = Start-Job { param($e,$v,$o)
        & $e -aquaserver GER -reportpath 'hmarkovi\ILAS_VMIN_DTS' -outputfilename $o -programNames 'NVLAX6*' -operations '6248|CSM' -visualIds $v -lotsfromfs 2>&1
    } -ArgumentList $exe,$v,$raw
    Wait-Job $j -Timeout 3600 | Out-Null
    "  job state: $($j.State)"
    Receive-Job $j | Select-Object -Last 2
    if ($j.State -ne 'Completed') { Stop-Job $j; "  FAILED/TIMEOUT batch $tag"; Remove-Job $j -Force; continue }
    Remove-Job $j -Force
    if (-not (Test-Path $raw)) { "  no raw output for batch $tag"; continue }
    python "$R\filter_csm_batch.py" $raw $filt
    if ($LASTEXITCODE -eq 0 -and (Test-Path $filt)) { Remove-Item $raw }
}
"ALL DONE"
