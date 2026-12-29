from pathlib import Path
import csv, re, os
import pandas as pd

ROOT = Path(r"R:\Products\NVL\NVL-AX\Analysis\2026_51_DTS Cores and Atom uniformity")
CSV_A = ROOT / "2026_52_final dataset DTS_ and HW.csv"
CSV_B = ROOT / "2026_52_NVLAX_Yaniv TF units dts data.csv"

VID_ALIASES = ["VISUAL_ID", "VISUALID", "Visual ID", "VisualId", "VID", "UNIT_ID", "Unit ID"]
LOT_ALIASES = ["Lot_CLASSHOT", "LotFromFs", "LOTFROMFS", "Lot", "LOT", "SortLot", "Classhot Lot"]

def find_col(cols, aliases):
    low = {str(c).strip().lower(): c for c in cols}
    for a in aliases:
        if a.lower() in low:
            return low[a.lower()]
    return None

def norm(s):
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())

def keysets(df):
    vid = find_col(df.columns, VID_ALIASES)
    lot = find_col(df.columns, LOT_ALIASES)
    if not vid or not lot:
        return vid, lot, set(), {"error": f"missing identifier columns vid={vid} lot={lot}"}
    ids = set(zip(df[vid].map(norm), df[lot].map(norm)))
    vids = set(df[vid].map(norm))
    lots = set(df[lot].map(norm))
    return vid, lot, ids, {"unique_pairs": len(ids), "unique_vid": len(vids), "unique_lot": len(lots)}

print("SOURCE_CSV", CSV_A)
print("SIZE_MB", round(CSV_A.stat().st_size/1048576, 3))
df = pd.read_csv(CSV_A, encoding="utf-8-sig", low_memory=False)
vid, lot, keys, summary = keysets(df)
print("ROWS", len(df))
print("COLUMNS", len(df.columns))
print("VID_COLUMN", vid)
print("LOT_COLUMN", lot)
print("KEY_SUMMARY", summary)
print("HEADERS")
for i,c in enumerate(df.columns,1): print(f"{i}: {c}")

if vid:
    print("VID_SAMPLE", df[vid].dropna().astype(str).head(20).tolist())
if lot:
    print("LOT_SAMPLE", df[lot].dropna().astype(str).head(20).tolist())

if CSV_B.exists():
    db = pd.read_csv(CSV_B, encoding="utf-8-sig", low_memory=False)
    vb, lb, kb, sb = keysets(db)
    overlap = keys & kb
    print("SECOND_ROWS", len(db))
    print("SECOND_COLUMNS", len(db.columns))
    print("SECOND_VID_COLUMN", vb)
    print("SECOND_LOT_COLUMN", lb)
    print("SECOND_KEY_SUMMARY", sb)
    print("OVERLAP_PAIRS", len(overlap))
    print("OVERLAP_PCT_SOURCE_A", round(100*len(overlap)/len(keys),3) if keys else None)
    print("OVERLAP_PCT_SOURCE_B", round(100*len(overlap)/len(kb),3) if kb else None)
