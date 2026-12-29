# Starts the local service behind the "Export to PPT" button of the NVLAX parametric report. Keep this window open while exporting.
# Runs on the PC of the person who exports (the report talks to 127.0.0.1:8765). Needs Python 3 with python-pptx and lxml.
param([int]$Port = 8765, [string]$OutDir = 'R:\Products\NVL\NVL-AX\Automatic PPT', [string]$Template = 'R:\Products\NVL\NVL-AX\Parametric tools automation\Parametric dashboard\2026_46_NVL-AX_Parametric_rollup.pptx')

$candidates = @()
foreach ($n in 'python', 'py') { $c = Get-Command $n -ErrorAction SilentlyContinue; if ($c) { $candidates += $c.Source } }
$candidates += Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object FullName
$py = $candidates | Where-Object { $_ -and ($_ -notmatch 'WindowsApps') } | Select-Object -First 1
if (-not $py) { Write-Host 'Python 3 was not found. Install Python 3 (python.org or Software Center) and run this script again.' -ForegroundColor Red; exit 1 }

& $py -c "import pptx, lxml" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing python-pptx for $py ..." -ForegroundColor Yellow
    & $py -m pip install --user python-pptx lxml
    & $py -c "import pptx, lxml" 2>$null
    if ($LASTEXITCODE -ne 0) { Write-Host 'python-pptx could not be installed (check the proxy / pip configuration).' -ForegroundColor Red; exit 1 }
}
& $py (Join-Path $PSScriptRoot 'ppt_export_service.py') --port $Port --out-dir $OutDir --template $Template
