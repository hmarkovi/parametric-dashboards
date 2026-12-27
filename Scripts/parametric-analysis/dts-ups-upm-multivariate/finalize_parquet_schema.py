"""Promote validated UPS core aliases in Parquet without re-reading the 2.5 GB CSV."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
CSV = HERE / "2026_52_final_dataset_DTS_UPS_UPM_merged.csv"
PARQUET = HERE / "2026_52_final_dataset_DTS_UPS_UPM_merged.parquet"
TEMP = HERE / "2026_52_final_dataset_DTS_UPS_UPM_merged.finalizing.parquet"


def main() -> None:
    report = json.loads((HERE / "merge_validation.json").read_text(encoding="utf-8"))
    verified = set(report.get("verified_canonical_alias_domains", []))
    if not {"AT", "CR"}.issubset(verified):
        raise ValueError(f"Core/Atom slot mapping not verified: {verified}")
    pf = pq.ParquetFile(PARQUET)
    old_names = pf.schema.names
    new_names = [c.removesuffix("_CANDIDATE") if "_CANDIDATE" in c and any(f"_{d}_" in c for d in verified) else c
                 for c in old_names]
    if len(new_names) != len(set(new_names)):
        raise ValueError("Renaming candidate columns would create duplicate Parquet fields")
    rename_map = {old: new for old, new in zip(old_names, new_names) if old != new}
    if not rename_map:
        pf.close()
        print("No candidate aliases to promote; schema already final.", flush=True)
        return
    writer: pq.ParquetWriter | None = None
    batches = 0
    rows = 0
    try:
        for batch in pf.iter_batches(batch_size=50_000, use_threads=True):
            renamed = batch.rename_columns(new_names)
            table = pa.Table.from_batches([renamed])
            if writer is None:
                writer = pq.ParquetWriter(TEMP, table.schema, compression="zstd", compression_level=6,
                                          use_dictionary=True, write_statistics=True)
            writer.write_table(table, row_group_size=50_000)
            batches += 1
            rows += table.num_rows
            print(f"finalized {rows:,} rows", flush=True)
    finally:
        if writer is not None:
            writer.close()
        pf.close()
    check = pq.ParquetFile(TEMP)
    count = check.metadata.num_rows
    fields = check.schema.names
    check.close()
    expected_rows = int(report["merged_input_rows"])
    if count != expected_rows:
        raise ValueError(f"Final Parquet row count mismatch: {count} != {expected_rows}")
    with CSV.open(encoding="utf-8-sig", newline="") as handle:
        csv_header = next(csv.reader(handle))
    if fields != csv_header:
        raise ValueError("Final Parquet schema does not exactly match the merged CSV header")
    os.replace(TEMP, PARQUET)
    # Compare one data row from the CSV and Parquet as strings.
    csv_first = pd.read_csv(CSV, dtype=str, keep_default_na=False, encoding="utf-8-sig", nrows=1)
    pq_first = pq.read_table(PARQUET, columns=csv_header).slice(0, 1).to_pandas().fillna("")
    if csv_first.astype(str).to_dict("records") != pq_first.astype(str).to_dict("records"):
        raise ValueError("First-row round-trip mismatch after schema promotion")
    out = {
        "parquet": str(PARQUET), "rows": count, "columns": len(fields),
        "bytes": PARQUET.stat().st_size, "csv_bytes": CSV.stat().st_size,
        "compression_ratio": round(CSV.stat().st_size / PARQUET.stat().st_size, 2),
        "promoted_candidate_columns": rename_map, "mapping_verified_domains": sorted(verified),
        "first_row_round_trip": "passed", "source_row_count_verified": True,
    }
    (HERE / "parquet_validation.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2), flush=True)


if __name__ == "__main__":
    main()
