from pathlib import Path
import build_parametric_tabs as b

p = Path(r"R:\Products\NVL\NVL-AX\PreSi models\Copy of NVL_AX_PARAMETRIC_DATA_26WW46.xlsx")
rows = b.read_xlsx_rows(p, "Parametric_Dashboard")
for i, r in enumerate(rows):
    if i < 8 or any("floor" in str(v).lower() for v in r.values()) or 76 <= i <= 96:
        print(i, {k: v for k, v in r.items() if k in "ABCDEFGHIJKL"})
