param(
    [string]$SiteDir = "D:\WebSites\binsplit-parametric-PyVir\binsplit-parametric",
    [string]$VenvDir = "D:\WebSites\binsplit-parametric-PyVir",
    [string]$ApprovedCsv = "",
    [string]$AppPoolName = ""
)

& (Join-Path $PSScriptRoot "bootstrap_binsplit.ps1") `
    -SiteDir $SiteDir `
    -VenvDir $VenvDir `
    -ApprovedCsv $ApprovedCsv `
    -AppPoolName $AppPoolName
exit $LASTEXITCODE
