from pathlib import Path
import build_parametric_tabs as b

p = Path(r"R:\Products\NVL\NVL-AX\PreSi models\Copy of NVL_AX_PARAMETRIC_DATA_26WW46.xlsx")
rows = b.read_xlsx_rows(p, "Parametric_Dashboard")
print(type(rows), len(rows))
for r in rows[:3]:
    print(r)
print("--- rows keyed by row-number?")
if rows and isinstance(rows[0], dict):
    print(list(rows[0].keys())[:20])
