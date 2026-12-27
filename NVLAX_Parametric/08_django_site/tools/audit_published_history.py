"""Read-only comparison of a published TP Parquet snapshot against a candidate store.

Checks previously published partitions, Visual ID + lot keys, columns and non-null
values. Changed non-null cells are counted separately for review: newer data can
legitimately supersede old values, so equality cannot be assumed from key coverage.
The exit code is nonzero if a previous partition, key, column, or populated value is lost.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq


def keys(df: pd.DataFrame) -> pd.Series:
    if "VISUAL_ID" not in df or "LOTFROMFS" not in df:
        raise ValueError("Both VISUAL_ID and LOTFROMFS are required for an unambiguous comparison")
    return (df["VISUAL_ID"].fillna("").astype(str).str.strip().str.upper() + "||" +
            df["LOTFROMFS"].fillna("").astype(str).str.strip().str.upper())


def audit_partition(old_path: Path, new_path: Path) -> dict:
    if not new_path.is_file():
        return {"missing_partition": True, "missing_keys": 0, "missing_columns": 0,
                "lost_nonnull": 0, "changed_nonnull": 0}
    old_cols = pq.read_schema(old_path).names
    new_cols = pq.read_schema(new_path).names
    old = pd.read_parquet(old_path)
    new = pd.read_parquet(new_path, columns=[c for c in new_cols if c in old_cols])
    old_key, new_key = keys(old), keys(new)
    if old_key.duplicated().any() or new_key.duplicated().any():
        raise ValueError(f"Duplicate Visual ID + lot key in {old_path.parent.name}; comparison is ambiguous")
    old.index, new.index = old_key, new_key
    missing_keys = old.index.difference(new.index)
    missing_columns = set(old_cols) - set(new_cols)
    common_keys = old.index.intersection(new.index)
    lost, changed = 0, 0
    for col in old_cols:
        if col in missing_columns:
            continue
        a, b = old.loc[common_keys, col], new.loc[common_keys, col]
        present = a.notna()
        lost += int((present & b.isna()).sum())
        comparable = present & b.notna()
        if comparable.any():
            same = a.loc[comparable].astype("string").eq(b.loc[comparable].astype("string")).fillna(False)
            changed += int((~same).sum())
    return {"missing_partition": False, "old_rows": len(old), "new_rows": len(new),
            "missing_keys": len(missing_keys), "missing_columns": len(missing_columns),
            "lost_nonnull": lost, "changed_nonnull": changed}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--published-parquet", required=True, type=Path)
    parser.add_argument("--candidate-parquet", required=True, type=Path)
    args = parser.parse_args(argv)
    sources = sorted(args.published_parquet.glob("TP=*/data.parquet"))
    if not sources:
        raise SystemExit("No published TP partitions found; no comparison was performed.")
    failure = False
    for path in sources:
        result = audit_partition(path, args.candidate_parquet / path.parent.name / "data.parquet")
        print(path.parent.name, " ".join(f"{key}={value}" for key, value in result.items()), flush=True)
        failure |= any(result.get(key, 0) for key in ("missing_partition", "missing_keys", "missing_columns", "lost_nonnull"))
    print(f"Audited {len(sources)} published partitions; {'loss detected' if failure else 'no missing keys, columns, or populated values'}. ")
    return 1 if failure else 0


if __name__ == "__main__":
    sys.exit(main())
