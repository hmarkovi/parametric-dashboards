"""P(hot) per CDIE FEM (UPM) quantile bucket, with a bucket-count robustness check.

Reuses the loaders of build_vmin_fem_dts_heat.py (same data scope, DTS threshold and Wilson CI) and prints
markdown tables to stdout. Writes no HTML.

Usage:
    python hot_by_fem_buckets.py                 # 5 buckets
    python hot_by_fem_buckets.py --buckets 10
    python hot_by_fem_buckets.py --robust 3 4 5 10 20
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
import pandas as pd
from scipy import stats

import build_vmin_fem_dts_heat as m


def trend(d: pd.DataFrame, k: int):
    """Cochran-Armitage z over k equal-count FEM buckets, plus first and last bucket P(hot)."""
    d = d.copy()
    d["bucket"] = pd.qcut(d.fem, k, labels=False, duplicates="drop")
    kk = int(d.bucket.max()) + 1
    cnt = d.groupby("bucket").hot.agg(["size", "sum"]).sort_index()
    t = np.arange(1, kk + 1, dtype=float)
    n_tot, pbar = cnt["size"].sum(), d.hot.mean()
    var = pbar * (1 - pbar) * (cnt["size"] @ t**2 - (cnt["size"] @ t) ** 2 / n_tot)
    z = float((t @ (cnt["sum"] - cnt["size"] * pbar)) / np.sqrt(var))
    first, last = cnt.iloc[0], cnt.iloc[-1]
    return z, first["sum"] / first["size"], last["sum"] / last["size"]


def bucket_table(g: pd.DataFrame, cores: list[str], k: int) -> None:
    g = g.copy()
    g["bucket"] = pd.qcut(g.fem, k, labels=False, duplicates="drop")
    kb = int(g.bucket.max()) + 1
    overall = g.hot.mean()
    hdr = (["FEM quantile", "FEM range", "Unit-cores", "Hot", "P(hot)", "95% CI", "Lift"]
           + [f"P(hot) {c}" for c in cores] + ["Units >=1 hot core"])
    print("| " + " | ".join(hdr) + " |")
    print("|" + "---|" * len(hdr))
    for b in range(kb):
        s = g[g.bucket == b]
        n, h = len(s), int(s.hot.sum())
        p = h / n
        lo, hi = m.wilson(h, n)
        ux = s.groupby("unit").hot.any()
        per = [f"{s[s.core == c].hot.mean():.1%}" if (s.core == c).any() else "n/a" for c in cores]
        tag = " (lowest FEM)" if b == 0 else (" (highest FEM)" if b == kb - 1 else "")
        row = ([f"Q{b + 1}{tag}", f"{s.fem.min():.4f}-{s.fem.max():.4f}", n, h, f"**{p:.1%}**",
                f"{lo:.1%}-{hi:.1%}", f"{p / overall:.2f}x"] + per + [f"{int(ux.sum())}/{len(ux)} ({ux.mean():.1%})"])
        print("| " + " | ".join(map(str, row)) + " |")
    ua = g.groupby("unit").hot.any()
    lo, hi = m.wilson(int(g.hot.sum()), len(g))
    allp = [f"{g[g.core == c].hot.mean():.1%}" for c in cores]
    row = (["All", f"{g.fem.min():.4f}-{g.fem.max():.4f}", len(g), int(g.hot.sum()), f"{overall:.1%}",
            f"{lo:.1%}-{hi:.1%}", "1.00x"] + allp + [f"{int(ua.sum())}/{len(ua)} ({ua.mean():.1%})"])
    print("| " + " | ".join(map(str, row)) + " |")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", nargs="+", default=m.FILES)
    ap.add_argument("--buckets", type=int, default=5, help="FEM quantile buckets for the table")
    ap.add_argument("--robust", type=int, nargs="+", default=[3, 4, 5, 10, 20],
                    help="bucket counts for the robustness check")
    a = ap.parse_args()

    df, colmap, _ = m.load(a.files)
    long = m.build_long(df, colmap)
    for kind in m.KINDS:
        g = long[long.kind == kind].copy()
        g["hot"] = g.dts > m.HOT_C
        cores = sorted(g.core.unique(), key=lambda c: int(c[1:]))
        print(f"\n### {kind}  ({len(g)} unit-cores, {g.unit.nunique()} units, "
              f"overall P(hot) {g.hot.mean():.1%}, hot = DTS > {m.HOT_C:g} C)")
        bucket_table(g, cores, a.buckets)
        z = trend(g, a.buckets)[0]
        print(f"\nCochran-Armitage ({a.buckets} buckets): z = {z:+.2f}, p = {2 * stats.norm.sf(abs(z)):.2g}")
        rho = stats.spearmanr(g.fem, g.hot.astype(float))
        print(f"Spearman FEM vs hot flag (no bucketing): rho = {rho.statistic:+.3f}, p = {rho.pvalue:.2g}")
        print("Bucket-count robustness (z, first-bucket P(hot), last-bucket P(hot)):")
        for kk in a.robust:
            z, pf, pl = trend(g, kk)
            print(f"  {kk:>2} buckets: z={z:+.2f}  first={pf:.1%}  last={pl:.1%}")
        u = g.groupby("unit").agg(fem=("fem", "mean"), hot=("hot", "any")).reset_index()
        ru = stats.spearmanr(u.fem, u.hot.astype(float))
        print(f"Per-unit (any hot core vs mean FEM): rho = {ru.statistic:+.3f}, p = {ru.pvalue:.2g}, n = {len(u)}")


if __name__ == "__main__":
    main()
