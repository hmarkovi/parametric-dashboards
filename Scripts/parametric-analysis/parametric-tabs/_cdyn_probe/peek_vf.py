import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build_parametric_tabs as b
WB = Path(r"R:\Products\NVL\NVL-AX\PreSi models\Copy of NVL_AX_PARAMETRIC_DATA_26WW46.xlsx")
rows = b.read_xlsx_rows(WB, b.PRESI_WB_VF_SHEET)
for start in (137, 205, 268):
    for n in range(start, start + 9):
        print(n, rows[n - 1])
    print("...")
    for n in range(start + 56, start + 66):
        print(n, rows[n - 1])
    print("=====")
