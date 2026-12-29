$ErrorActionPreference = 'Stop'
python 'C:\Users\hmarkovi\Downloads\NVLH_Parametric-main\development\validation\audit_dts_jmp_sources.py'
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
