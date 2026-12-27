#!/usr/bin/env python3
"""Second-level analysis of the Atom DTS spread: does the A2 hot excess depend on U5 FEM/UPM, SICC or Sort location?

Inputs
  * Atom DTS raw AQUA pulls (Classhot op 6248, OCC_DTS test) -> per-unit Atom means (reuses atom-dts-spread).
  * Parametric columns read from the daily NVLAX Vmin CSVs (and optional extra AQUA pulls for units absent there):
      - Sort U1.U5 FEM FULLDIE and UPM columns
      - all SICC columns (Sort U5 and Classhot), split into Atom / Core / Other
      - Sort U5 lot, wafer, X, Y
Outputs (never overwrites an existing file)
  * <stem>.html          interactive report
  * <stem>_features.csv  per-feature statistics (all features)
  * <stem>_units.csv     merged per-unit table (targets, geometry, key features)

Target: a2_excess = T_A2 - mean(T_A0, T_A1, T_A3), per unit.  HIGH group = hot Atom is A2 and a2_excess >= 90th percentile.
All statistics are associations, not proof of cause.
"""
from __future__ import annotations

import argparse
import glob
import html
import re
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atom-dts-spread"))
import build_atom_dts_spread_selection as spread  # noqa: E402

try:
    import pyarrow.csv as pacsv
except ImportError:  # pragma: no cover
    pacsv = None

META = ["VISUAL_ID", "LOTFROMFS", "Lot_CLASSHOT", "Program Name_CLASSHOT", "DevRevStep_SORT_U1.U5", "Lot_SORT_U1.U5"]
GEO = ["SORT_LOT_U1.U5", "SORT_WAFER_U1.U5", "SORT_X_U1.U5", "SORT_Y_U1.U5"]
NON_NUMERIC = set(META) | {"SORT_LOT_U1.U5", "SORT_WAFER_U1.U5"}
HIGH_PCT = 90
SEED = 7


# ----------------------------------------------------------------------------- data loading
def pick_columns(header: list[str]) -> list[str]:
    keep = []
    for raw in header:
        c = raw.lstrip("\ufeff").strip('"')
        if c in META or c in GEO:
            keep.append(raw)
        elif c.endswith("U1.U5") and "FEM" in c and "FULLDIE" in c:
            keep.append(raw)
        elif c.startswith("UPM_") and c.endswith("U1.U5"):
            keep.append(raw)
        elif "SICC" in c.upper():
            keep.append(raw)
    return keep


def read_params(files: list[str], want: set[str]) -> pd.DataFrame:
    """Latest non-null value per unit across the given CSVs (chronological order)."""
    acc: pd.DataFrame | None = None
    for f in files:
        t0 = time.time()
        header = pd.read_csv(f, nrows=0, encoding="utf-8-sig").columns.tolist()
        cols = [c.lstrip("\ufeff") for c in pick_columns(header)]
        if pacsv is not None:
            df = pacsv.read_csv(
                f,
                read_options=pacsv.ReadOptions(encoding="utf8"),
                convert_options=pacsv.ConvertOptions(include_columns=cols, strings_can_be_null=True),
            ).to_pandas()
        else:
            df = pd.read_csv(f, usecols=cols, dtype=str, encoding="utf-8-sig", low_memory=False)
        df.columns = [c.lstrip("\ufeff").strip('"') for c in df.columns]
        df["VISUAL_ID"] = df["VISUAL_ID"].astype(str).str.strip().str.upper()
        df = df[df.VISUAL_ID.isin(want)].copy()
        for c in df.columns:
            if c not in NON_NUMERIC:
                df[c] = pd.to_numeric(df[c], errors="coerce").astype("float32")
        acc = df if acc is None else pd.concat([acc, df], ignore_index=True, sort=False)
        if len(acc) > 3 * len(want):
            acc = acc.groupby("VISUAL_ID", sort=False).last().reset_index()
        print(f"  {Path(f).name}: {len(df)} target rows ({time.time() - t0:.1f}s)", flush=True)
    return acc.groupby("VISUAL_ID", sort=False).last()


def sicc_domain(name: str) -> str | None:
    u = name.upper()
    if "U1.U2" in u or "U1.U4" in u:  # hub / GT rails are not Core or Atom
        return None
    stage = "Sort U5" if "U1.U5" in u else "Classhot"
    if re.search(r"ATOM|_AT\d|-AT[A-Z0-9]|ATSRAM", u):
        return f"SICC Atom ({stage})"
    if re.search(r"CORE|_IA\d|-IA\d|-CR|-CCF", u):
        return f"SICC Core ({stage})"
    return f"SICC Other ({stage})"


ATOM_IDX = re.compile(r"(ATOM|_AT|-ATA0|-AT)(\d)")


def add_atom_contrasts(t: pd.DataFrame, cols: list[str]) -> tuple[pd.DataFrame, list[str]]:
    """Per-Atom SICC columns -> A2 minus the mean of A0, A1, A3 (same measurement, other Atom index)."""
    groups: dict[str, dict[str, str]] = {}
    for c in cols:
        m = ATOM_IDX.search(c)
        if m:
            groups.setdefault(c[: m.start(2)] + "#" + c[m.end(2):], {})[m.group(2)] = c
    new = {}
    for key, mem in groups.items():
        if all(k in mem for k in "0123"):
            new["A2-vs-others | " + key] = t[mem["2"]].astype(float) - t[[mem[k] for k in "013"]].astype(float).mean(axis=1)
    if not new:
        return t, []
    return pd.concat([t, pd.DataFrame(new, index=t.index)], axis=1), list(new)


def short_label(name: str, width: int = 78) -> str:
    text = name
    if "::" in text:
        text = text.split("::", 1)[1]
    text = text.replace("POWER_X_SCREEN_K_", "").replace("POWER_X_MEASURE_E_", "")
    text = text.replace("TPI_UPM::UPM_X_SCREEN_K_START_X_X_X_X_FEM_CALC_UPM_FEM_", "FEM_")
    text = text.replace("_SORT_U1.U5", " (S U5)").replace("|PC_SORT_U1.U5", " (S U5)").replace("_CLASSHOT", " (CH)")
    return text if len(text) <= width else text[: width - 1] + "…"


def build_units(atom_raws: list[Path], params: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    units, _, load_stats = spread.load_raw(atom_raws)
    per_unit = units.groupby("unit").agg(
        T_A0=("T_A0", "mean"), T_A1=("T_A1", "mean"), T_A2=("T_A2", "mean"), T_A3=("T_A3", "mean"),
        lot=("lot", "first"), n_lots=("lot", "nunique"),
    )
    per_unit = spread.add_metrics(per_unit)
    per_unit["a2_excess"] = per_unit.T_A2 - per_unit[["T_A0", "T_A1", "T_A3"]].mean(axis=1)
    thr = float(np.nanpercentile(per_unit.a2_excess, HIGH_PCT))
    per_unit["high_a2"] = (per_unit.hot_atom.eq("A2") & per_unit.a2_excess.ge(thr)).astype(int)
    per_unit.index.name = "unit"
    load_stats["high_threshold"] = thr
    covered = per_unit.index.intersection(params.index)
    load_stats["units_total"] = len(per_unit)
    load_stats["units_with_params"] = len(covered)
    table = per_unit.join(params, how="left")
    return table, per_unit, load_stats


# ----------------------------------------------------------------------------- statistics
def add_geometry(t: pd.DataFrame) -> pd.DataFrame:
    t = t.copy()
    x, y = t["SORT_X_U1.U5"], t["SORT_Y_U1.U5"]
    t["cx"] = (x.min() + x.max()) / 2
    t["cy"] = (y.min() + y.max()) / 2
    dx, dy = x - t.cx, y - t.cy
    t["sort_r"] = np.hypot(dx, dy)
    t["sort_theta"] = np.arctan2(dy, dx)
    t["sort_wafer_id"] = t["Lot_SORT_U1.U5"].astype(str) + "_" + t["SORT_WAFER_U1.U5"].astype(str)
    return t


def rank_frame(df: pd.DataFrame) -> pd.DataFrame:
    return df.rank(method="average")


def corr_vs_target(feat: pd.DataFrame, target: pd.Series, groups: pd.Series | None) -> pd.DataFrame:
    """Spearman rho of every column vs the target (overall and after removing a group mean from both)."""
    fr = rank_frame(feat)
    tr = target.rank()
    out = {}
    if groups is not None:
        tr_w = tr - tr.groupby(groups).transform("mean")
        fr_w = fr - fr.groupby(groups).transform("mean")
    for c in fr.columns:
        m = fr[c].notna() & tr.notna()
        n = int(m.sum())
        rho = np.nan
        rho_w = np.nan
        if n >= 30 and fr.loc[m, c].nunique() > 2:
            rho = float(np.corrcoef(fr.loc[m, c].to_numpy(float), tr[m].to_numpy(float))[0, 1])
            if groups is not None:
                a = fr_w.loc[m, c].to_numpy(float)
                b = tr_w[m].to_numpy(float)
                if a.std() > 0 and b.std() > 0:
                    rho_w = float(np.corrcoef(a, b)[0, 1])
        out[c] = (n, rho, rho_w)
    res = pd.DataFrame(out, index=["n", "rho", "rho_within"]).T
    return res


def auc_high_vs_rest(feat: pd.DataFrame, high: pd.Series) -> pd.Series:
    res = {}
    for c in feat.columns:
        v = feat[c]
        m = v.notna()
        h = high[m].to_numpy().astype(bool)
        n1, n0 = int(h.sum()), int((~h).sum())
        if n1 < 5 or n0 < 5 or v[m].nunique() < 3:
            res[c] = np.nan
            continue
        r = stats.rankdata(v[m].to_numpy(float))
        res[c] = (r[h].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)
    return pd.Series(res)


def bh_fdr(p: np.ndarray) -> np.ndarray:
    p = np.asarray(p, float)
    out = np.full_like(p, np.nan)
    ok = np.isfinite(p)
    pv = p[ok]
    order = np.argsort(pv)
    ranked = pv[order] * len(pv) / (np.arange(len(pv)) + 1)
    ranked = np.minimum.accumulate(ranked[::-1])[::-1]
    back = np.empty_like(ranked)
    back[order] = np.minimum(ranked, 1.0)
    out[ok] = back
    return out


def feature_table(t: pd.DataFrame, families: dict[str, list[str]], target_cols: list[str]) -> pd.DataFrame:
    rows = []
    all_cols = [c for cols in families.values() for c in cols]
    feat = t[all_cols]
    fam_of = {c: f for f, cols in families.items() for c in cols}
    base = pd.DataFrame({"feature": all_cols, "family": [fam_of[c] for c in all_cols]}).set_index("feature")
    base["label"] = [short_label(c) for c in all_cols]
    base["auc_high_vs_rest"] = auc_high_vs_rest(feat, t.high_a2)
    for tgt in target_cols:
        res = corr_vs_target(feat, t[tgt], t["lot"])
        res_w = corr_vs_target(feat, t[tgt], t["sort_wafer_id"])
        base[f"n_{tgt}"] = res["n"]
        base[f"rho_{tgt}"] = res["rho"]
        base[f"rho_within_classhot_lot_{tgt}"] = res["rho_within"]
        base[f"rho_within_sort_wafer_{tgt}"] = res_w["rho_within"]
    n = base["n_a2_excess"].to_numpy(float)
    r = base["rho_a2_excess"].to_numpy(float)
    tstat = r * np.sqrt((n - 2) / np.maximum(1e-12, 1 - r**2))
    p = 2 * stats.t.sf(np.abs(tstat), n - 2)
    base["p_a2_excess"] = p
    base["fdr_a2_excess"] = bh_fdr(p)
    base["abs_rho"] = base["rho_a2_excess"].abs()
    return base.reset_index().sort_values("abs_rho", ascending=False)


def adj_r2_dummies(y: pd.Series, g: pd.Series) -> tuple[float, int]:
    d = pd.DataFrame({"y": y, "g": g}).dropna()
    if d.empty:
        return np.nan, 0
    grand = d.y.mean()
    ss_tot = ((d.y - grand) ** 2).sum()
    means = d.groupby("g").y.transform("mean")
    ss_res = ((d.y - means) ** 2).sum()
    k = d.g.nunique() - 1
    n = len(d)
    r2 = 1 - ss_res / ss_tot
    return float(1 - (1 - r2) * (n - 1) / max(1, n - k - 1)), k


def ridge_cv(X: np.ndarray, y: np.ndarray, groups: np.ndarray | None, alphas: list[float], folds: int = 5) -> tuple[float, float]:
    """5-fold CV R2 of ridge regression; returns (best R2, alpha). Random folds if groups is None, else grouped folds."""
    rng = np.random.default_rng(SEED)
    n = len(y)
    if groups is None:
        fold = rng.permutation(n) % folds
    else:
        uniq = np.unique(groups)
        assign = dict(zip(rng.permutation(uniq), np.arange(len(uniq)) % folds))
        fold = np.array([assign[g] for g in groups])
    best = (-np.inf, np.nan)
    for a in alphas:
        pred = np.zeros(n)
        for k in range(folds):
            tr, te = fold != k, fold == k
            mu, sd = X[tr].mean(axis=0), X[tr].std(axis=0)
            sd[sd == 0] = 1
            xtr, xte = (X[tr] - mu) / sd, (X[te] - mu) / sd
            ym = y[tr].mean()
            if xtr.shape[1] > xtr.shape[0]:  # dual form
                kmat = xtr @ xtr.T
                coef = xtr.T @ np.linalg.solve(kmat + a * np.eye(len(kmat)), y[tr] - ym)
            else:
                coef = np.linalg.solve(xtr.T @ xtr + a * np.eye(xtr.shape[1]), xtr.T @ (y[tr] - ym))
            pred[te] = xte @ coef + ym
        r2 = 1 - ((y - pred) ** 2).sum() / ((y - y.mean()) ** 2).sum()
        if r2 > best[0]:
            best = (float(r2), a)
    return best


def prep_block(t: pd.DataFrame, cols: list[str], max_missing: float = 0.4) -> np.ndarray:
    d = t[cols].astype(float)
    d = d.loc[:, d.isna().mean() <= max_missing]
    d = d.loc[:, d.std(skipna=True) > 0]
    return d.fillna(d.median()).to_numpy()


def block_models(t: pd.DataFrame, families: dict[str, list[str]]) -> pd.DataFrame:
    d = t.dropna(subset=["a2_excess", "SORT_X_U1.U5", "SORT_Y_U1.U5", "sort_r"]).copy()
    y = d.a2_excess.to_numpy(float)
    wafer = d.sort_wafer_id.to_numpy()
    def fam(*names: str) -> list[str]:
        return [c for n in names for c in families.get(n, [])]

    sicc_ac = fam("SICC Atom (Sort U5)", "SICC Core (Sort U5)", "SICC Atom (Classhot)", "SICC Core (Classhot)")
    blocks = {
        "FEM (24)": ("cont", families.get("FEM", [])),
        "UPM U5 (all)": ("cont", families.get("UPM U5", [])),
        "SICC Atom+Core, Sort U5": ("cont", fam("SICC Atom (Sort U5)", "SICC Core (Sort U5)")),
        "SICC Atom+Core, Classhot": ("cont", fam("SICC Atom (Classhot)", "SICC Core (Classhot)")),
        "A2-vs-other-Atoms SICC contrasts": ("cont", fam("A2 contrasts")),
        "SICC Atom+Core, both": ("cont", sicc_ac),
        "Die position (X, Y, r, angle)": ("cont", ["SORT_X_U1.U5", "SORT_Y_U1.U5", "sort_r", "sort_theta"]),
        "Sort wafer identity": ("dummy", ["sort_wafer_id"]),
        "Classhot lot identity": ("dummy", ["lot"]),
    }
    combo = families.get("FEM", []) + families.get("UPM U5", []) + sicc_ac + ["SORT_X_U1.U5", "SORT_Y_U1.U5", "sort_r", "sort_theta"]
    blocks["FEM + UPM + SICC + die position"] = ("cont", combo)
    alphas_c = [30, 300, 3000, 30000, 300000]
    rows = []
    for name, (kind, cols) in blocks.items():
        if kind == "dummy":
            X = pd.get_dummies(d[cols[0]], dtype=float).to_numpy()
            alphas = [1, 10, 100]
        else:
            X = prep_block(d, cols)
            alphas = alphas_c
        if X.shape[1] == 0:
            continue
        r_rand, a1 = ridge_cv(X, y, None, alphas)
        r_grp = ridge_cv(X, y, wafer, alphas)[0] if kind == "cont" else np.nan
        rows.append({"block": name, "n_features": X.shape[1], "cv_r2_random_units": r_rand, "cv_r2_unseen_sort_wafers": r_grp})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------- report
ATOM_COLORS = spread.ATOM_COLORS
FAMILY_ORDER = ["FEM", "UPM U5", "A2 contrasts", "SICC Atom (Sort U5)", "SICC Core (Sort U5)", "SICC Other (Sort U5)",
                "SICC Atom (Classhot)", "SICC Core (Classhot)", "SICC Other (Classhot)", "Die position"]


def fig_blocks(models: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    fig.add_bar(name="random units (5-fold)", x=models.block, y=models.cv_r2_random_units, marker_color="#1261a0")
    fig.add_bar(name="unseen Sort wafers (grouped 5-fold)", x=models.block, y=models.cv_r2_unseen_sort_wafers, marker_color="#bc6c25")
    fig.update_layout(
        title="How much of the A2 excess each parameter block predicts (cross-validated R²)",
        barmode="group", yaxis_title="CV R² (0 = no predictive power)", template="plotly_white", height=520,
        legend=dict(orientation="h", y=-0.28), margin=dict(b=170),
    )
    fig.update_xaxes(tickangle=-20)
    return fig


def fig_top_features(ft: pd.DataFrame) -> go.Figure:
    fams = [f for f in FAMILY_ORDER if f in set(ft.family)]
    fig = make_subplots(rows=len(fams), cols=1, subplot_titles=fams, vertical_spacing=0.07)
    for i, fam in enumerate(fams, start=1):
        top = ft[ft.family.eq(fam)].dropna(subset=["rho_a2_excess"]).head(10).iloc[::-1]
        fig.add_bar(y=top.label, x=top.rho_a2_excess, orientation="h", name="overall", marker_color="#1261a0", showlegend=i == 1, row=i, col=1)
        fig.add_bar(y=top.label, x=top.rho_within_classhot_lot_a2_excess, orientation="h", name="within Classhot lot", marker_color="#bc6c25", showlegend=i == 1, row=i, col=1)
    fig.update_layout(
        title="Strongest Spearman correlations with the A2 excess (top 10 per family, ranked by |overall|)",
        template="plotly_white", barmode="group", height=330 * len(fams), legend=dict(orientation="h", y=1.02),
        margin=dict(l=420),
    )
    fig.update_xaxes(title_text="Spearman rho", range=[-0.6, 0.6])
    return fig


def fig_scatter(t: pd.DataFrame, ft: pd.DataFrame, k: int = 6) -> go.Figure:
    top = ft.dropna(subset=["rho_a2_excess"]).head(k)
    fig = make_subplots(rows=2, cols=3, subplot_titles=[f"{r.label} (rho {r.rho_a2_excess:+.2f})" for r in top.itertuples()])
    for i, r in enumerate(top.itertuples()):
        row, col = i // 3 + 1, i % 3 + 1
        for grp, color, name in ((0, "#9aa5b1", "rest"), (1, "#bc6c25", "HIGH A2")):
            s = t[t.high_a2.eq(grp)]
            fig.add_scatter(x=s[r.feature], y=s.a2_excess, mode="markers", marker=dict(size=4, color=color, opacity=0.6),
                            name=name, showlegend=i == 0, row=row, col=col, text=s.index,
                            hovertemplate="%{text}<br>x=%{x:.4g}<br>A2 excess=%{y:.2f}<extra></extra>")
    fig.update_layout(title="A2 excess vs the six most correlated parameters", template="plotly_white", height=720)
    fig.update_yaxes(title_text="A2 excess (°C)")
    return fig


def fig_auc(ft: pd.DataFrame) -> go.Figure:
    d = ft.dropna(subset=["auc_high_vs_rest"]).copy()
    d["dev"] = (d.auc_high_vs_rest - 0.5).abs()
    top = d.sort_values("dev", ascending=False).head(25).iloc[::-1]
    fig = go.Figure(go.Bar(y=top.label, x=top.auc_high_vs_rest - 0.5, orientation="h", base=0.5,
                           marker_color=np.where(top.auc_high_vs_rest >= 0.5, "#bc6c25", "#1261a0"),
                           customdata=top.family, hovertemplate="%{y}<br>AUC=%{x:.3f}<br>%{customdata}<extra></extra>"))
    fig.update_layout(title="HIGH-A2 units vs the rest: AUC per parameter (0.5 = no separation)", template="plotly_white",
                      height=760, margin=dict(l=420), xaxis=dict(range=[0.3, 0.7], title="AUC (P[HIGH > rest])"))
    return fig


def fig_geometry(t: pd.DataFrame) -> go.Figure:
    g = t.dropna(subset=["SORT_X_U1.U5", "SORT_Y_U1.U5", "a2_excess"])
    piv = g.pivot_table(index="SORT_Y_U1.U5", columns="SORT_X_U1.U5", values="a2_excess", aggfunc="mean")
    cnt = g.pivot_table(index="SORT_Y_U1.U5", columns="SORT_X_U1.U5", values="a2_excess", aggfunc="size")
    piv = piv.where(cnt >= 3)
    fig = make_subplots(rows=1, cols=3, subplot_titles=("Mean A2 excess by die position (n>=3)", "Units per die position", "Mean A2 excess vs radius"),
                        column_widths=[0.36, 0.30, 0.34])
    fig.add_heatmap(z=piv.values, x=piv.columns, y=piv.index, colorscale="RdBu_r", zmid=float(g.a2_excess.mean()), colorbar=dict(x=0.35, len=0.8, title="°C"), row=1, col=1)
    fig.add_heatmap(z=cnt.values, x=cnt.columns, y=cnt.index, colorscale="Greys", showscale=False, row=1, col=2)
    bins = pd.cut(g.sort_r, np.arange(0, g.sort_r.max() + 2, 2))
    prof = g.groupby(bins, observed=True).a2_excess.agg(["mean", "sem", "size"]).dropna()
    mid = [iv.mid for iv in prof.index]
    fig.add_scatter(x=mid, y=prof["mean"], error_y=dict(type="data", array=2 * prof["sem"].fillna(0)), mode="markers+lines",
                    marker_color="#1261a0", name="mean ± 2 SE", row=1, col=3)
    fig.update_xaxes(title_text="Sort X", row=1, col=1)
    fig.update_xaxes(title_text="Sort X", row=1, col=2)
    fig.update_xaxes(title_text="distance from approximate wafer centre (die units)", row=1, col=3)
    fig.update_yaxes(title_text="Sort Y", row=1, col=1)
    fig.update_layout(template="plotly_white", height=520, showlegend=False)
    return fig


def fig_groups(t: pd.DataFrame) -> go.Figure:
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Classhot lot", "Sort wafer (top 15 by mean, n>=8)"), column_widths=[0.55, 0.45])
    lots = t.groupby("lot").a2_excess.median().sort_values().index
    for lot in lots:
        fig.add_box(y=t.loc[t.lot.eq(lot), "a2_excess"], name=lot, boxpoints=False, marker_color="#1261a0", showlegend=False, row=1, col=1)
    w = t.dropna(subset=["sort_wafer_id"]).groupby("sort_wafer_id").a2_excess.agg(["mean", "size", "sem"])
    w = w[w["size"] >= 8].sort_values("mean", ascending=False).head(15).iloc[::-1]
    fig.add_bar(y=w.index, x=w["mean"], orientation="h", error_x=dict(type="data", array=2 * w["sem"].fillna(0)), marker_color="#bc6c25", row=1, col=2)
    fig.update_yaxes(title_text="A2 excess (°C)", row=1, col=1)
    fig.update_xaxes(tickangle=-60, row=1, col=1)
    fig.update_xaxes(title_text="mean A2 excess (°C)", row=1, col=2)
    fig.update_layout(template="plotly_white", height=620, margin=dict(b=120))
    return fig


def table_html(df: pd.DataFrame, fmt: dict[str, str] | None = None) -> str:
    fmt = fmt or {}
    head = "".join(f"<th>{html.escape(str(c))}</th>" for c in df.columns)
    body = []
    for r in df.itertuples(index=False):
        cells = []
        for c, v in zip(df.columns, r):
            if isinstance(v, (float, np.floating)):
                v = "" if not np.isfinite(v) else format(v, fmt.get(c, ".3f"))
            cells.append(f"<td>{html.escape(str(v))}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>"


def make_report(t: pd.DataFrame, ft: pd.DataFrame, models: pd.DataFrame, var_share: pd.DataFrame, cov: pd.DataFrame, st: dict) -> str:
    figs = [
        ("Predictive power by parameter block", fig_blocks(models)),
        ("Strongest correlations per family", fig_top_features(ft)),
        ("Top parameters vs the A2 excess", fig_scatter(t, ft)),
        ("HIGH-A2 group separation", fig_auc(ft)),
        ("Sort location", fig_geometry(t)),
        ("Lot and wafer level", fig_groups(t)),
    ]
    parts = []
    for i, (title, fig) in enumerate(figs):
        parts.append(f"<h2>{html.escape(title)}</h2>" + fig.to_html(full_html=False, include_plotlyjs="cdn" if i == 0 else False))
    sig = ft[(ft.fdr_a2_excess < 0.05) & (ft.abs_rho >= 0.1)]
    top_tbl = ft.dropna(subset=["rho_a2_excess"]).head(30)[["family", "label", "n_a2_excess", "rho_a2_excess", "rho_within_classhot_lot_a2_excess", "rho_within_sort_wafer_a2_excess", "auc_high_vs_rest", "fdr_a2_excess"]]
    top_tbl = top_tbl.rename(columns={"n_a2_excess": "n", "rho_a2_excess": "rho", "rho_within_classhot_lot_a2_excess": "rho within lot",
                                       "rho_within_sort_wafer_a2_excess": "rho within wafer", "auc_high_vs_rest": "AUC high", "fdr_a2_excess": "FDR"})
    css = ("body{font-family:Segoe UI,Arial,sans-serif;margin:24px;max-width:1500px}h1{margin-bottom:4px}"
           "table{border-collapse:collapse;font-size:12px;margin:8px 0}th,td{border:1px solid #ccd;padding:3px 8px;text-align:right}"
           "td:nth-child(2),th:nth-child(2){text-align:left}.note{color:#555;font-size:13px;max-width:1100px}")
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Atom DTS A2 dependency analysis</title><style>{css}</style></head><body>
<h1>Atom DTS A2 excess: parametric dependencies</h1>
<p class="note">Target <b>a2_excess</b> = T_A2 minus the mean of T_A0, T_A1, T_A3 (per unit, averaged over its Classhot rows). HIGH group = hottest Atom is A2 and
a2_excess &gt;= {st['high_threshold']:.2f} °C (90th percentile). Parameters are read at Sort U1.U5 (FEM, UPM, SICC, die position) and Classhot (SICC).
Correlations are associations: they do not prove cause. Rank correlations; "within lot / wafer" removes the group mean before correlating.</p>
<h2>Population and coverage</h2>
<p class="note">{st['units_with_params']} of {st['units_total']} units have parametric data ({st['units_with_params'] / st['units_total']:.0%}); HIGH group n = {int(t.high_a2.sum())}
({int(t.loc[t.high_a2.eq(1), 'SORT_X_U1.U5'].notna().sum())} with parametrics). Features tested: {len(ft)}; significant (FDR &lt; 0.05 and |rho| &gt;= 0.1): {len(sig)}.</p>
{table_html(cov)}
<h2>Variance share by grouping (adjusted R²)</h2>
{table_html(var_share)}
{''.join(parts)}
<h2>Top 30 parameters by |rho|</h2>
{table_html(top_tbl, {'n': '.0f'})}
</body></html>"""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--atom-raw", nargs="+", required=True, type=Path, help="Atom DTS raw AQUA CSVs")
    ap.add_argument("--weekly-glob", default=r"R:\Products\NVL\NVL-AX\Weekly data pull\Vmin_2026*.csv")
    ap.add_argument("--extra-csv", nargs="*", default=[], help="extra AQUA pulls with the same column names (read last)")
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--stem", required=True)
    args = ap.parse_args()

    outs = [args.out_dir / f"{args.stem}{s}" for s in (".html", "_features.csv", "_units.csv")]
    clash = [p for p in outs if p.exists()]
    if clash:
        raise SystemExit(f"Refusing to overwrite: {clash}")

    t_all = time.time()
    atom_units, _, _ = spread.load_raw(list(args.atom_raw))
    want = set(atom_units.unit.str.upper())
    files = sorted(f for f in glob.glob(args.weekly_glob) if re.search(r"Vmin_\d{8}\.csv$", f)) + list(args.extra_csv)
    print(f"{len(want)} target units, {len(files)} parameter files", flush=True)
    params = read_params(files, want)
    t, base, st = build_units(list(args.atom_raw), params)
    t = add_geometry(t)

    cols = [c for c in params.columns if c not in NON_NUMERIC]
    families: dict[str, list[str]] = {k: [] for k in FAMILY_ORDER if k not in ("A2 contrasts", "Die position")}
    for c in cols:
        if "SICC" in c.upper():
            dom = sicc_domain(c)
            if dom:
                families[dom].append(c)
        elif "FEM" in c and "FULLDIE" in c:
            families["FEM"].append(c)
        elif c.startswith("UPM_") and c.endswith("U1.U5"):
            families["UPM U5"].append(c)
    families = {k: [c for c in v if t[c].notna().sum() >= 100 and t[c].nunique() > 2] for k, v in families.items()}
    atom_cols = families["SICC Atom (Sort U5)"] + families["SICC Atom (Classhot)"]
    t, contrast_cols = add_atom_contrasts(t, atom_cols)
    families["A2 contrasts"] = [c for c in contrast_cols if t[c].notna().sum() >= 100 and t[c].nunique() > 2]
    geo_cols = ["SORT_X_U1.U5", "SORT_Y_U1.U5", "sort_r", "sort_theta"]
    families["Die position"] = geo_cols
    print({k: len(v) for k, v in families.items()}, flush=True)

    ft = feature_table(t, families, ["a2_excess", "T_A2", "hot_excess"])
    models = block_models(t, {k: v for k, v in families.items() if k != "Die position"})

    d = t.dropna(subset=["a2_excess"])
    shares = []
    for name, g in (("Classhot lot", d.lot), ("Sort lot", d["Lot_SORT_U1.U5"]), ("Sort wafer (lot+wafer)", d.sort_wafer_id)):
        r2, k = adj_r2_dummies(d.a2_excess, g)
        shares.append({"grouping": name, "groups": k + 1, "adjusted R²": r2})
    xy = d.dropna(subset=["SORT_X_U1.U5"]).copy()
    xy["pos"] = (xy["SORT_X_U1.U5"] // 3).astype(int).astype(str) + "_" + (xy["SORT_Y_U1.U5"] // 3).astype(int).astype(str)
    r2, k = adj_r2_dummies(xy.a2_excess, xy.pos)
    shares.append({"grouping": "Die position (3x3 die bins, pooled over wafers)", "groups": k + 1, "adjusted R²": r2})
    var_share = pd.DataFrame(shares)

    cov = t.assign(has=t["SORT_X_U1.U5"].notna()).groupby("lot").agg(units=("has", "size"), with_parametrics=("has", "sum"),
                                                                       high_a2=("high_a2", "sum")).reset_index()
    cov["coverage %"] = 100 * cov.with_parametrics / cov.units
    cov = cov.sort_values("coverage %").head(12)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    outs[0].write_text(make_report(t, ft, models, var_share, cov, st), encoding="utf-8")
    ft.to_csv(outs[1], index=False)
    keep = ["lot", "T_A0", "T_A1", "T_A2", "T_A3", "hot_atom", "hot_excess", "a2_excess", "high_a2", "Lot_SORT_U1.U5", "SORT_WAFER_U1.U5",
            "SORT_X_U1.U5", "SORT_Y_U1.U5", "sort_r"] + [c for c in ft.feature.head(25) if c not in geo_cols]
    t[[c for c in keep if c in t.columns]].to_csv(outs[2])
    print("models:\n", models.round(3).to_string(index=False))
    print("variance share:\n", var_share.round(3).to_string(index=False))
    print(ft.dropna(subset=["rho_a2_excess"]).head(12)[["family", "label", "rho_a2_excess", "rho_within_classhot_lot_a2_excess", "auc_high_vs_rest", "fdr_a2_excess"]].round(3).to_string(index=False))
    print(f"wrote {outs[0]} ({time.time() - t_all:.0f}s)")


if __name__ == "__main__":
    main()
