"""Parity of the full-width store against the verified slim store: same partitions, same keys, same cells in every slim column."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

ROOT = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull")
SLIM, FULL = ROOT / "Parquet_store_all" / "parquet", ROOT / "Parquet_store_full" / "parquet"
sp = {p.parent.name: p for p in SLIM.glob("TP=*/data.parquet")}
fp = {p.parent.name: p for p in FULL.glob("TP=*/data.parquet")}
print("partitions slim", len(sp), "full", len(fp), "only slim", sorted(set(sp) - set(fp)), "only full", sorted(set(fp) - set(sp)))
bad = 0
tot_rows = 0
extra_cols = 0
for tp in sorted(set(sp) & set(fp)):
    s_names, f_names = pq.read_schema(sp[tp]).names, pq.read_schema(fp[tp]).names
    miss = [c for c in s_names if c not in f_names]
    common = [c for c in s_names if c in f_names]
    s = pd.read_parquet(sp[tp], columns=common)
    f = pd.read_parquet(fp[tp], columns=common)
    s["_k"] = s["VISUAL_ID"].astype(str).str.upper() + "||" + s["LOTFROMFS"].fillna("").astype(str).str.upper()
    f["_k"] = f["VISUAL_ID"].astype(str).str.upper() + "||" + f["LOTFROMFS"].fillna("").astype(str).str.upper()
    s, f = s.set_index("_k").sort_index(), f.set_index("_k").sort_index()
    tot_rows += len(s)
    extra_cols += len(f_names) - len(common)
    problems = []
    if miss:
        problems.append(f"{len(miss)} slim columns absent in full")
    if not s.index.equals(f.index):
        problems.append(f"key sets differ (slim {len(s)} vs full {len(f)})")
    else:
        nd = 0
        for c in common:
            if c == "_k":
                continue
            a, b = s[c], f[c]
            if pd.api.types.is_numeric_dtype(a) and pd.api.types.is_numeric_dtype(b):
                same = (a.to_numpy(float) == b.to_numpy(float)) | (a.isna().to_numpy() & b.isna().to_numpy())
            else:
                aa, bb = a.astype("string"), b.astype("string")
                same = ((aa == bb) | (aa.isna() & bb.isna())).fillna(False).to_numpy()
            if not same.all():
                nd += 1
                if nd <= 3:
                    problems.append(f"column {c}: {(~same).sum()} cell(s) differ")
        if nd:
            problems.append(f"{nd} column(s) with differences")
    if problems:
        bad += 1
        print(tp, "MISMATCH", problems)
print(f"compared {len(set(sp) & set(fp))} partitions, {tot_rows} units; {extra_cols} extra (raw) columns in the full store; partitions with problems: {bad}")
sys.exit(1 if bad else 0)
