param(
    [string]$SiteDir = "D:\WebSites\binsplit-parametric-PyVir\binsplit-parametric",
    [string]$VenvDir = "D:\WebSites\binsplit-parametric-PyVir",
    [string]$ApprovedCsv = "",
    [string]$AppPoolName = ""
)

$ErrorActionPreference = "Stop"

function Write-Step([string]$Text) { Write-Host "`n[$((Get-Date).ToString('HH:mm:ss'))] $Text" -ForegroundColor Cyan }

try {
    $python = Join-Path $VenvDir "Scripts\python.exe"
    if (-not (Test-Path $python)) { throw "Python executable not found: $python" }
    if (-not (Test-Path (Join-Path $SiteDir "manage.py"))) { throw "manage.py not found: $SiteDir" }

    if (-not $ApprovedCsv) {
        foreach ($candidate in @(
            (Join-Path $PSScriptRoot "2026_49_approved_emails_list.csv"),
            (Join-Path $SiteDir "2026_49_approved_emails_list.csv")
        )) {
            if (Test-Path $candidate) { $ApprovedCsv = $candidate; break }
        }
    }

    Write-Step "Installing packages from requirements.txt"
    & $python -m pip install --disable-pip-version-check --upgrade pip
    & $python -m pip install --disable-pip-version-check -r (Join-Path $SiteDir "requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "Package installation failed" }

    Write-Step "Creating production secret key"
    $localSettings = Join-Path $SiteDir "nvlaxsite\local_settings.py"
    if (-not (Test-Path $localSettings)) {
        $secret = & $python -c "import secrets; print(secrets.token_urlsafe(48))"
        Set-Content -Path $localSettings -Value @(
            "# Generated on the IIS server. Never commit or email this file.",
            "SECRET_KEY = $($secret | ConvertTo-Json)",
            ""
        ) -Encoding UTF8
        Write-Host "Created $localSettings"
    } else {
        Write-Host "Secret-key file already exists; keeping it"
    }

    Push-Location $SiteDir
    try {
        $env:NVLAX_LOCAL = "0"
        $env:NVLAX_ALLOWED_HOSTS = "binsplit-parametric.intel.com,localhost,127.0.0.1"
        $env:NVLAX_CONTACT_EMAIL = "hodayah.hadar.markovits@intel.com"

        Write-Step "Creating database tables"
        & $python manage.py migrate --noinput
        if ($LASTEXITCODE -ne 0) { throw "Database migration failed" }

        Write-Step "Collecting static files"
        & $python manage.py collectstatic --noinput
        if ($LASTEXITCODE -ne 0) { throw "Static-file collection failed" }

        if ($ApprovedCsv) {
            Write-Step "Importing approved users and distribution lists"
            & $python manage.py import_access_list $ApprovedCsv
            if ($LASTEXITCODE -ne 0) { throw "Approved-list import failed" }
        } else {
            Write-Warning "Approved CSV was not found. Access import was skipped."
        }

        Write-Step "Running Django and deployment checks"
        & $python manage.py check --deploy
        if ($LASTEXITCODE -ne 0) { throw "Django deployment check failed" }
    } finally {
        Pop-Location
    }

    Write-Step "Testing external report-data access"
    $dataCandidates = @(
        "\\ger\ec\proj\ha\mmgbd\MMGBD_PSA\Products\NVL\NVL-AX\Parametric tools automation\Published",
        "\\GER\ec\proj\ha\mmgbd\MMGBD_PSA\Products\NVL\NVL-AX\Parametric tools automation\Published"
    )
    $accessible = $false
    foreach ($path in $dataCandidates) {
        if (Test-Path $path) {
            $htmlCount = @(Get-ChildItem $path -Filter "*.html" -File -ErrorAction SilentlyContinue).Count
            Write-Host "Report-data UNC is accessible: $path ($htmlCount HTML files)" -ForegroundColor Green
            $accessible = $true
            break
        }
    }
    if (-not $accessible) {
        Write-Warning "Report-data UNC is not accessible under the current identity. A faceless IIS account or share permissions are required."
    }

    if (-not $AppPoolName) {
        try {
            Import-Module WebAdministration -ErrorAction Stop
            $site = Get-Website | Where-Object {
                $_.Name -eq "binsplit-parametric.intel.com" -or
                $_.PhysicalPath -eq $SiteDir
            } | Select-Object -First 1
            if ($site) { $AppPoolName = $site.ApplicationPool }
        } catch {
            $AppPoolName = ""
        }
    }

    if ($AppPoolName) {
        Write-Step "Recycling IIS application pool: $AppPoolName"
        $appcmd = "$env:SystemRoot\System32\inetsrv\appcmd.exe"
        if (Test-Path $appcmd) {
            & $appcmd recycle apppool "/apppool.name=$AppPoolName"
            if ($LASTEXITCODE -ne 0) { throw "IIS recycle failed for app pool $AppPoolName" }
        } elseif (Get-Command Restart-WebAppPool -ErrorAction SilentlyContinue) {
            Import-Module WebAdministration
            Restart-WebAppPool -Name $AppPoolName
        } else {
            throw "IIS recycle tools not found"
        }
    } else {
        Write-Warning "App-pool name was not found. Ask IIS/IT to recycle the binsplit-parametric application pool."
    }

    Write-Host "`nBOOTSTRAP COMPLETE" -ForegroundColor Green
    Write-Host "Open: https://binsplit-parametric.intel.com"
}
catch {
    Write-Host "`nBOOTSTRAP FAILED: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
