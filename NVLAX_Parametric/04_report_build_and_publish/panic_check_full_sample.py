"""Panic check: compare two parametric-tabs run folders statistic by statistic.

Typical uses
  * OLD sampled run (e.g. the published 12/19 dashboard) vs a NEW full-sample run: reports how far every sampled
    statistic (N, medians, fits, percentiles, DTS buckets, S2T) was from the full-sample value.
  * Cap vs no-cap run of the same input: every statistic must be identical (the cap may only change plotted points).

    python panic_check_full_sample.py <old_run_dir> <new_run_dir> [--tol 1e-9] [--out mismatches.csv]

Compared files (when present in both): vmin_fits.csv, sicc_summary.csv, sicc_s2t.csv, dts_bucket_summary.csv.
Rows are matched on the non-numeric key columns (plus Selection/Core/Freq style identifiers).
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

FILES = ["vmin_fits.csv", "sicc_summary.csv", "sicc_s2t.csv", "dts_bucket_summary.csv"]
ID_HINTS = {"freqghz", "core", "n", "nfit"}


def split_cols(df):
    keys, vals = [], []
    for c in df.columns:
        if not pd.api.types.is_numeric_dtype(df[c]) or c.lower() in ("freqghz", "core", "corner", "module"):
            keys.append(c)
        else:
            vals.append(c)
    return keys, vals


def compare(name, a, b, tol):
    keys, vals = split_cols(a)
    keys = [k for k in keys if k in b.columns]
    vals = [v for v in vals if v in b.columns]
    a = a.drop_duplicates(keys).set_index(keys)
    b = b.drop_duplicates(keys).set_index(keys)
    out = []
    only_a, only_b = a.index.difference(b.index), b.index.difference(a.index)
    for k in only_a:
        out.append((name, k, "(row)", "present", "missing"))
    for k in only_b:
        out.append((name, k, "(row)", "missing", "present"))
    both = a.index.intersection(b.index)
    for v in vals:
        x, y = a.loc[both, v].astype(float), b.loc[both, v].astype(float)
        bad = ~((x - y).abs() <= tol * np.maximum(1.0, np.maximum(x.abs(), y.abs()))) & ~(x.isna() & y.isna())
        for k in both[bad.values]:
            out.append((name, k, v, x.loc[k], y.loc[k]))
    return out, len(both), len(only_a), len(only_b)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("old")
    ap.add_argument("new")
    ap.add_argument("--tol", type=float, default=1e-9)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    rows, summary = [], []
    for f in FILES:
        po, pn = Path(a.old) / f, Path(a.new) / f
        if not (po.exists() and pn.exists()):
            summary.append(f"{f}: skipped (missing in {'old' if not po.exists() else 'new'})")
            continue
        mm, nb, oa, ob = compare(f, pd.read_csv(po), pd.read_csv(pn), a.tol)
        rows += mm
        summary.append(f"{f}: {nb} matched rows, {oa} only-old, {ob} only-new, {len(mm)} mismatching cells")
    print("\n".join(summary))
    if a.out:
        pd.DataFrame(rows, columns=["file", "key", "column", "old", "new"]).to_csv(a.out, index=False)
        print("mismatches ->", a.out)
    sys.exit(1 if rows else 0)


if __name__ == "__main__":
    main()

