param([switch]$RunNow)

$ErrorActionPreference = 'Stop'
$root = 'R:\Products\NVL\NVL-AX\Weekly data pull'
$python = 'C:\Users\hmarkovi\AppData\Local\Programs\Python\Python312\python.exe'
$tabs = $PSScriptRoot
$store = Join-Path $root 'Parquet_store_full'
$logDir = Join-Path $root 'Daily_report_logs'
New-Item -ItemType Directory -Force $logDir | Out-Null
$statusPath = Join-Path $logDir ('store_validation_' + (Get-Date -Format 'yyyyMMdd') + '.json')

$pythonScript = @"
import json, subprocess, sys
from pathlib import Path
root = Path(r'''$root''')
store = Path(r'''$store''')
tabs = Path(r'''$tabs''')
health = root / 'Vmin_health.csv'
status = {
    'tag': 'NVLAX-store-validation-20261223',
    'runTime': __import__('datetime').datetime.now().isoformat(timespec='seconds'),
    'storeStatus': None,
    'storeVerify': None,
    'publishedReport': None,
    'health': None,
    'errors': [],
    'deletionAllowed': False,
}
try:
    status['storeStatus'] = subprocess.run([sys.executable, str(tabs/'unit_store.py'), 'status', '--store', str(store)], capture_output=True, text=True, check=False).stdout
    v = subprocess.run([sys.executable, str(tabs/'unit_store.py'), 'verify', '--store', str(store)], capture_output=True, text=True, check=False)
    status['storeVerify'] = v.stdout.strip()
    if v.returncode:
        status['errors'].append('unit_store verify failed')
except Exception as exc:
    status['errors'].append('store check failed: ' + str(exc))
try:
    if health.exists():
        status['health'] = ''.join(health.read_text(encoding='utf-8', errors='replace').splitlines()[-1:])
except Exception as exc:
    status['errors'].append('health check failed: ' + str(exc))
pub = Path(r'''R:\Products\NVL\NVL-AX\Parametric tools automation\Published\NVLAX_Parametric_Tracking_LATEST.html''')
status['publishedReport'] = {'exists': pub.exists(), 'lastWriteTime': pub.stat().st_mtime if pub.exists() else None}
print(json.dumps(status, indent=2))
"@

$temp = Join-Path $env:TEMP ('nvlax_store_validation_' + [guid]::NewGuid().ToString('N') + '.py')
$pythonScript | Set-Content -Encoding UTF8 $temp
& $python $temp 2>&1 | Tee-Object -FilePath $statusPath.Replace('.json','.log')
$rc = $LASTEXITCODE
Remove-Item $temp -Force -ErrorAction SilentlyContinue
if ($rc -ne 0) { exit $rc }

try {
  $logText = Get-Content $statusPath.Replace('.json','.log') -Raw -ErrorAction SilentlyContinue
  $start = $logText.LastIndexOf('{')
  if ($start -ge 0) {
    $jsonText = $logText.Substring($start)
    $jsonText | Set-Content -Encoding UTF8 $statusPath
  }
} catch {}

exit 0
