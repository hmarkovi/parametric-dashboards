import csv
import glob
import re
from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull")
store = set()
for f in glob.glob(str(ROOT / "Parquet_store_all" / "parquet" / "TP=*" / "data.parquet")):
    store |= set(pq.ParquetFile(f).schema_arrow.names)
allc = set()
for p in glob.glob(str(ROOT / "By-Class-TP-final/*.csv")) + glob.glob(str(ROOT / "Vmin_2*.csv")):
    with open(p, newline="", encoding="utf-8-sig", errors="replace") as fh:
        allc |= set(next(csv.reader(fh)))
miss = sorted(allc - store)


def cat(c):
    base = re.split(r"_(?=[^_]*$)", c)[0] if "_" in c else c
    m = re.match(r"^([A-Za-z][A-Za-z ]+?)[_\d]", c)
    return (m.group(1) if m else c.split("_")[0])[:30]


cnt = Counter(cat(c) for c in miss)
print("missing", len(miss))
for k, v in cnt.most_common(45):
    print(f"{v:5d}  {k}")
print("--- store (kept) categories")
cnt2 = Counter(cat(c) for c in store)
for k, v in cnt2.most_common(25):
    print(f"{v:5d}  {k}")
for kw in ("Handler", "Cell", "TIU", "Socket", "Tester", "Machine", "Thermal", "Pan", "ILAS", "UPS"):
    print(kw, "missing", sum(kw.lower() in c.lower() for c in miss), "kept", sum(kw.lower() in c.lower() for c in store))
