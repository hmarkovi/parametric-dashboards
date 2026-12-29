$ErrorActionPreference='Stop'
python 'C:\Users\hmarkovi\Downloads\NVLH_Parametric-main\development\validation\audit_overlap_stream.py'
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
