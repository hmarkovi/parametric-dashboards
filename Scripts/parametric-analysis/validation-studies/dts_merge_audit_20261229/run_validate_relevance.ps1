$ErrorActionPreference='Stop'
python 'C:\Users\hmarkovi\Downloads\NVLH_Parametric-main\development\validation\validate_dts_merge_relevance.py'
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
