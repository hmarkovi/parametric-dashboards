import csv
import glob
import json
import os
import sys
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull")
store_cols = set()
for f in glob.glob(str(ROOT / "Parquet_store_all" / "parquet" / "TP=*" / "data.parquet")):
    store_cols |= set(pq.ParquetFile(f).schema_arrow.names)
print("store columns", len(store_cols))


def header(p):
    with open(p, newline="", encoding="utf-8-sig", errors="replace") as fh:
        return next(csv.reader(fh))


raw = {}
for label, pat in [("per-TP", "By-Class-TP-final/*.csv"), ("daily", "Vmin_2*.csv"), ("merged", "By-Class-TP-final_ALL/Vmin_ByClassTP_ALL_*.csv")]:
    cols = set()
    n = 0
    for p in glob.glob(str(ROOT / pat)):
        cols |= set(header(p))
        n += 1
    raw[label] = cols
    print(label, "files", n, "cols", len(cols), "missing in store", len(cols - store_cols), sorted(cols - store_cols)[:15])
    print("   store-only vs", label, len(store_cols - cols))
# the cross-product parquet (a separate input, not part of the store)
xs = set()
for p in glob.glob(r"R:\Products\NVL\NVL-AX\Cross product comper\*.parquet"):
    xs |= set(pq.ParquetFile(p).schema_arrow.names)
print("cross-product cols", len(xs), "of which in store", len(xs & store_cols))
