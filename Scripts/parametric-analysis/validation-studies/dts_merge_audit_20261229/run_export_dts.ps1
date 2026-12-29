$ErrorActionPreference = 'Stop'
$jmp = 'C:\Program Files\SAS\JMPPRO\17\jmp.exe'
$jsl = 'C:\Users\hmarkovi\Downloads\NVLH_Parametric-main\development\validation\export_dts_jmp_tables.jsl'
& $jmp $jsl
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
