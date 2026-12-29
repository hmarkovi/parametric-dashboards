$ErrorActionPreference = 'Stop'
$root = 'R:\Products\NVL\NVL-AX\Weekly data pull'
$tabs = 'C:\Users\hmarkovi\Downloads\parametric-dashboards\Scripts\parametric-analysis\parametric-tabs'
$python = 'C:\Users\hmarkovi\AppData\Local\Programs\Python\Python312\python.exe'
$out = 'C:\Users\hmarkovi\Downloads\parametric-dashboards\local_review\deletion_lists_20261223'
New-Item -ItemType Directory -Force $out | Out-Null

Push-Location $tabs
& $python unit_store.py retention --store (Join-Path $root 'Parquet_store_full') --csv-dir (Join-Path $root 'By-Class-TP-final') 2>&1 |
  Tee-Object -FilePath (Join-Path $out 'retention_dryrun.txt') | Out-Null
Pop-Location

$eligible = @()
Get-ChildItem (Join-Path $root 'By-Class-TP-final_ALL') -File -ErrorAction SilentlyContinue |
  Where-Object { $_.Name -like 'Vmin_ByClassTP_ALL_*.csv' -or $_.Name -like 'Vmin_ByClassTP_ALL_*parametric_tabs*' } |
  ForEach-Object { $eligible += [pscustomobject]@{Path=$_.FullName;Reason='Old merged ALL artifact';Apply=$false} }
Get-ChildItem $root -Directory -ErrorAction SilentlyContinue |
  Where-Object { $_.Name -match '^_ilas_.*202612(19|20|21)' -or $_.Name -match '^_ilas_weekly_202612(19|20|21)' } |
  ForEach-Object { $eligible += [pscustomobject]@{Path=$_.FullName;Reason='Stale ILAS pull folder';Apply=$false} }
Get-ChildItem (Join-Path 'C:\Users\hmarkovi\Downloads\parametric-dashboards' 'local_review') -Directory -ErrorAction SilentlyContinue |
  Where-Object { $_.Name -match 'scratch|full_store_build|smoke|_dry_run' } |
  ForEach-Object { $eligible += [pscustomobject]@{Path=$_.FullName;Reason='Scratch validation/build output';Apply=$false} }
$slim = Join-Path $root 'Parquet_store_all'
if (Test-Path $slim) { $eligible += [pscustomobject]@{Path=$slim;Reason='Superseded slim store';Apply=$false} }
$eligible | Export-Csv -NoTypeInformation -Encoding UTF8 (Join-Path $out 'other_deletion_candidates.csv')

[pscustomobject]@{
  Tag='NVLAX-deletion-list-20261223';
  ApplyAllowed=$false;
  Store='Parquet_store_full';
  RetentionList=(Join-Path $out 'retention_dryrun.txt');
  OtherList=(Join-Path $out 'other_deletion_candidates.csv');
  CoverageProof='Required before any Apply: full store status/verify plus raw-column parity and key coverage';
} | ConvertTo-Json -Depth 3 | Set-Content -Encoding UTF8 (Join-Path $out 'MANIFEST.json')

Write-Output (Join-Path $out 'MANIFEST.json')
