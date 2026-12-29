import sys, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build_parametric_tabs as b
WB = Path(r"R:\Products\NVL\NVL-AX\PreSi models\Copy of NVL_AX_PARAMETRIC_DATA_26WW46.xlsx")
cols = set(); hits = []
rows = list(b.read_xlsx_rows(WB, b.PRESI_WB_VF_SHEET))
print("rows", len(rows))
for n, cells in enumerate(rows, 1):
    for k, v in cells.items():
        if v.strip():
            cols.add(k)
            if k not in ("A", "B") and len(hits) < 40:
                hits.append((n, k, v[:60]))
print("columns used:", sorted(cols))
for h in hits:
    print(h)
for n, cells in enumerate(rows, 1):
    if re.match(r"Clkd", cells.get("A", ""), re.I):
        print(n, cells.get("A"))
