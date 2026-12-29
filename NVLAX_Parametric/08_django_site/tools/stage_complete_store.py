"""Stage a complete website TP store from the validated aggregate plus historical partitions.

This never alters the current store or the live release. Existing historical partitions are
copied first, then aggregate rows are upserted into their longest matching TP partition (or a
new full-program partition). Each staged partition is verified before it replaces its copy.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[3]
TABS = REPO / "Scripts" / "parametric-analysis" / "parametric-tabs"
sys.path.insert(0, str(TABS))
import build_daily_report as daily  # noqa: E402
import weekly_parquet_store as store  # noqa: E402

TP_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def partition_name(program: str, existing: list[str]) -> str:
    matches = [name for name in existing if program.startswith(name)]
    return max(matches, key=len) if matches else program


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--aggregate", required=True, type=Path)
    ap.add_argument("--source-store", required=True, type=Path)
    ap.add_argument("--staged-store", required=True, type=Path)
    args = ap.parse_args(argv)
    if args.staged_store.exists():
        raise SystemExit("Staged store must be a new directory; refusing to overwrite an existing store.")
    source_parquet = args.source_store / "parquet"
    if not source_parquet.is_dir():
        raise SystemExit("Source store has no parquet directory.")
    if args.aggregate.is_dir():  # a per-unit store folder (unit_store.py): its report columns are the aggregate
        b = daily.builder
        parts = b.parquet_parts(args.aggregate)
        d = b.discover(b.parquet_header(parts))
        df, reason = b.load_parquet(parts, set(d.usecols) | set(store.KEY_COLS)), ""
    else:
        df, reason = daily.read_source(args.aggregate)
    if df is None or df.empty:
        raise SystemExit(f"Aggregate unavailable or empty: {reason}")
    prog_col = next((name for name in daily.builder.PROGRAM_COL_CANDIDATES if name in df), None)
    if not prog_col or df[prog_col].isna().any():
        raise SystemExit("Aggregate has missing program names; refusing an incomplete TP store.")
    programs = df[prog_col].astype(str).str.strip()
    bad = sorted({name for name in programs.unique() if not TP_RE.fullmatch(name)})
    if bad:
        raise SystemExit(f"Invalid program names; refusing to use them as paths: {bad[:5]}")
    shutil.copytree(args.source_store, args.staged_store, ignore=shutil.ignore_patterns(".lock", "reports", "*.tmp"))
    staged_parquet = args.staged_store / "parquet"
    existing = [p.name[3:] for p in staged_parquet.glob("TP=*") if p.is_dir()]
    assignments = programs.map(lambda name: partition_name(name, existing))
    results = []
    for tp, rows in df.groupby(assignments, sort=True):
        part = store.part_path(args.staged_store, tp)
        old = daily.pd.read_parquet(part) if part.exists() else None
        merged = store.upsert(old, rows)
        # Ensure Parquet columns have uniform types after mixed numeric/text source promotion.
        text_columns = {c for c in merged.columns if merged[c].dtype == object and
                daily.pd.api.types.infer_dtype(merged[c], skipna=True) in
                ("mixed", "mixed-integer", "mixed-integer-float")}
        for column in text_columns:
            merged[column] = merged[column].astype("string")
        part.parent.mkdir(parents=True, exist_ok=True)
        temp = part.with_name("data.parquet.tmp")
        merged.to_parquet(temp, engine="pyarrow", compression="zstd", index=False)
        cols = [c for c in store.KEY_COLS if c in merged]
        back = daily.pd.read_parquet(temp, columns=cols)
        if len(back) != len(merged) or set(store.make_key(back)) != set(store.make_key(merged)):
            raise SystemExit(f"Partition verification failed for {tp}; staged store is not publishable.")
        temp.replace(part)
        results.append({"tp": tp, "rows": len(merged), "aggregate_rows": len(rows)})
        print(f"Staged {tp}: {len(merged)} rows ({len(rows)} aggregate rows)", flush=True)
    summary = {"created": dt.datetime.now().isoformat(timespec="seconds"), "aggregate": str(args.aggregate),
               "aggregate_rows": len(df), "partitions_updated": len(results), "partitions": results}
    (args.staged_store / "aggregate_manifest.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"Staged {len(results)} TP partitions from {len(df)} aggregate rows.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# IMPLEMENTATION-TAG: DJANGO-STORE-CONSUMER; STATUS: DONE-UNVALIDATED; SNAPSHOT: store-flow-20261223
