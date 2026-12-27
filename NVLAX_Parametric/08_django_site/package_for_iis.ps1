param(
    [string]$OutputZip = "$env:TEMP\binsplit-parametric-django.zip",
    [string]$TargetShare = "\\HAGWWW1306.ger.corp.intel.com\binsplit-parametric$",
    [string]$ApprovedCsv = "\\ger\ec\proj\ha\mmgbd\MMGBD_PSA\Products\NVL\NVL-AX\Parametric tools automation\Published\2026_49_approved_emails_list.csv",
    [switch]$Deploy
)

$ErrorActionPreference = "Stop"
$source = $PSScriptRoot
$stage = Join-Path ([IO.Path]::GetTempPath()) ("binsplit-django-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $stage | Out-Null

$include = @("app.py", "manage.py", "requirements.txt", "web.config", "nvlaxsite", "portal", "templates", "tools")
foreach ($name in $include) {
    $item = Join-Path $source $name
    if (-not (Test-Path $item)) { throw "Missing package item: $item" }
    Copy-Item $item (Join-Path $stage $name) -Recurse -Force
}

Get-ChildItem $stage -Recurse -Directory | Where-Object {
    $_.Name -in @("__pycache__", ".pytest_cache", ".mypy_cache", "logs", "pylibs")
} | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem $stage -Recurse -File | Where-Object {
    $_.Name -like "*.pyc" -or
    $_.Name -in @("db.sqlite3", "db.sqlite3-wal", "db.sqlite3-shm", "local_settings.py", ".env") -or
    $_.Name -like ".env.*" -or
    $_.Name -like "*approved_emails*" -or
    $_.Extension -in @(".xlsx", ".xls")
} | Remove-Item -Force -ErrorAction SilentlyContinue

Write-Warning "The package includes web.config as-is. Check it for secrets before sharing or deploying the package."
if (Test-Path $OutputZip) { Remove-Item $OutputZip -Force }
Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $OutputZip -Force

$uploadedTo = $null
if ($Deploy) {
    if (-not (Test-Path -LiteralPath $TargetShare -PathType Container)) {
        throw "Deployment target directory not found: $TargetShare"
    }
    Copy-Item $OutputZip -Destination (Join-Path $TargetShare "binsplit-parametric-django.zip") -Force
    if (Test-Path $ApprovedCsv) {
        Copy-Item $ApprovedCsv -Destination (Join-Path $TargetShare "2026_49_approved_emails_list.csv") -Force
    }
    foreach ($item in Get-ChildItem $stage -Force) {
        $target = Join-Path $TargetShare $item.Name
        if ($item.Name -eq "web.config" -and (Test-Path -LiteralPath $target -PathType Leaf)) {
            Write-Host "Preserving existing IIS web.config: $target"
            continue
        }
        Copy-Item $item.FullName $target -Recurse -Force
    }
    $uploadedTo = Join-Path $TargetShare "binsplit-parametric-django.zip"
}

Remove-Item $stage -Recurse -Force
[pscustomobject]@{
    Zip = $OutputZip
    UploadedTo = $uploadedTo
}
