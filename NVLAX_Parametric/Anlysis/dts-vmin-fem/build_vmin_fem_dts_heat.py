"""Classhot Vmin vs CDIE FEM, coloured by DTS: Atom (4.6 GHz) and Core (5.4 GHz), NVLAX 25M and later Class TPs.

Source : R:\\Products\\NVL\\NVL-AX\\Weekly data pull\\By-Class-TP-final\\NVLAX62A0H25{M0,M1,M2,N0,N1}.csv
Scope  : CLASSHOT only. Rows without a Program Name_CLASSHOT are dropped, engineering variants (...X##) are dropped,
         and the latest CLASSHOT record (LOTS End Date Time_CLASSHOT) is kept per VISUAL_ID.
X      : UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U5 / 9154  (CDIE FEM)
Y      : ILAS Vmin (setter instance) at 4.6 GHz (Atom A0-A3) / 5.4 GHz (Core C0-C3)
Colour : ILAS MaxDTS_C of the same instance that set that Vmin (blue = cold, red = hot, clipped to P1-P99 of each graph)

Per (unit, core) the ILAS instance with the highest valid Vmin is used, and its Vmin / DTS / Setter are taken together.
Nothing is overwritten: the HTML name carries a timestamp.
"""

from __future__ import annotations

import argparse
import html
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from scipy import stats

WEEKLY = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final")
OUT_DIR = Path(r"R:\Products\NVL\NVL-AX\Analysis\2026_51_DTS Cores and Atom uniformity")
FILES = [f"NVLAX62A0H25{k}.csv" for k in ("M0", "M1", "M2", "N0", "N1")]

FEM_COL = "UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U5"
FEM_DIV = 9154.0
PROG, END, BIN = "Program Name_CLASSHOT", "LOTS End Date Time_CLASSHOT", "FUNCTIONAL_BIN_CLASSHOT"
META = ["VISUAL_ID", "LOTFROMFS", PROG, END, BIN, "SORT_LOT_U1.U5", "SORT_WAFER_U1.U5"]
VMIN_VALID = (0.2, 1.8)
ENGINEERING = re.compile(r"X\d+$")

KINDS = {
    "Atom": dict(doms=("AT",), freq=4.6, prefix="A", label="Atom"),
    "Core": dict(doms=("CR", "CRFCT"), freq=5.4, prefix="C", label="Core"),
}
SYMBOLS = ["circle", "square", "diamond", "triangle-up"]
ILAS_RX = re.compile(
    r"^ILAS_(?P<dom>CRFCT|CR|AT)(?P<d>\d+)_(?P<corner>FMIN|F\d+)_Flow(?P<flow>[^_]+)"
    r"_Freq(?P<freq>[0-9]+(?:\.[0-9]+)?)_C(?P<core>\d+)_(?P<metric>Vmin|MaxDTS_C|Setter)$"
)
N_PERM = 2000
SEED = 7


def parse_col(name: str):
    m = ILAS_RX.match(name)
    if not m or m["corner"] == "FMIN":
        return None
    freq = float(m["freq"])
    for kind, cfg in KINDS.items():
        if m["dom"] in cfg["doms"] and abs(freq - cfg["freq"]) < 1e-6:
            return kind, (m["dom"], m["d"], m["corner"], m["flow"]), int(m["core"]), m["metric"]
    return None


# ----------------------------------------------------------------------------- loading
def load(files: list[str]) -> tuple[pd.DataFrame, dict, dict]:
    frames, colmap, log = [], {}, {"files": {}}
    for name in files:
        path = WEEKLY / name
        header = pd.read_csv(path, nrows=0, encoding="utf-8-sig").columns.tolist()
        ilas = {}
        for c in header:
            parsed = parse_col(c)
            if parsed:
                ilas[c] = parsed
        colmap.update(ilas)
        use = [c for c in META + [FEM_COL] if c in header] + list(ilas)
        df = pd.read_csv(path, usecols=use, dtype=str, encoding="utf-8-sig", low_memory=False)
        n_raw = len(df)
        prog = df[PROG].fillna("").str.strip()
        has_classhot = prog.ne("")
        engineering = has_classhot & prog.str.contains(ENGINEERING)
        keep = has_classhot & ~engineering
        log["files"][name] = dict(rows=n_raw, no_classhot=int((~has_classhot).sum()),
                                  engineering=int(engineering.sum()), kept=int(keep.sum()))
        df = df[keep].copy()
        vcols = [c for c, p in ilas.items() if p[3] == "Vmin"]
        df["_has_ilas"] = df[vcols].apply(pd.to_numeric, errors="coerce").notna().any(axis=1) if vcols else False
        df["_file"] = name
        frames.append(df)
    allrows = pd.concat(frames, ignore_index=True)
    allrows["VISUAL_ID"] = allrows["VISUAL_ID"].str.strip().str.upper()
    allrows["_end"] = pd.to_datetime(allrows[END], errors="coerce", utc=True)
    before = len(allrows)
    # latest CLASSHOT record per unit, preferring records that carry ILAS Vmin
    allrows = allrows.sort_values(["VISUAL_ID", "_has_ilas", "_end"], kind="stable").drop_duplicates("VISUAL_ID", keep="last")
    log["classhot_rows"] = before
    log["duplicate_rows_dropped"] = before - len(allrows)
    log["units"] = len(allrows)
    return allrows.reset_index(drop=True), colmap, log


def build_long(df: pd.DataFrame, colmap: dict) -> pd.DataFrame:
    base = pd.DataFrame({
        "unit": df["VISUAL_ID"], "lot": df["LOTFROMFS"], "program": df[PROG], "file": df["_file"],
        "bin": df[BIN] if BIN in df else "", "sort_lot": df.get("SORT_LOT_U1.U5", ""),
        "wafer": df.get("SORT_WAFER_U1.U5", ""),
        "fem": pd.to_numeric(df[FEM_COL], errors="coerce") / FEM_DIV,
    })
    out = []
    r = np.arange(len(df))
    for kind, cfg in KINDS.items():
        cores = sorted({v[2] for v in colmap.values() if v[0] == kind})
        for core in cores:
            keys = sorted({v[1] for v in colmap.values() if v[0] == kind and v[2] == core})
            V, D, S = [], [], []
            for key in keys:
                cols = {v[3]: c for c, v in colmap.items() if v[0] == kind and v[1] == key and v[2] == core}
                if "Vmin" not in cols or "MaxDTS_C" not in cols:
                    continue
                V.append(pd.to_numeric(df[cols["Vmin"]], errors="coerce").to_numpy(float))
                D.append(pd.to_numeric(df[cols["MaxDTS_C"]], errors="coerce").to_numpy(float))
                S.append(df[cols["Setter"]].fillna("").to_numpy(object) if "Setter" in cols
                         else np.full(len(df), "", dtype=object))
            if not V:
                continue
            V, D, S = np.vstack(V).T, np.vstack(D).T, np.vstack(S).T
            valid = (V > VMIN_VALID[0]) & (V < VMIN_VALID[1])
            filled = np.where(valid, V, -np.inf)
            idx = filled.argmax(1)
            ok = np.isfinite(filled.max(1))
            part = base.copy()
            part["kind"], part["core"] = kind, f"{cfg['prefix']}{core}"
            part["vmin"] = np.where(ok, V[r, idx], np.nan)
            part["dts"] = D[r, idx]
            part["setter"] = [str(s).split("::")[-1] for s in S[r, idx]]
            out.append(part)
    long = pd.concat(out, ignore_index=True)
    return long[long.vmin.notna() & long.dts.notna() & long.fem.notna() & np.isfinite(long.dts)].reset_index(drop=True)


# ----------------------------------------------------------------------------- statistics
def pstr(p: float) -> str:
    return "n/a" if p is None or not np.isfinite(p) else ("<0.001" if p < 0.001 else f"{p:.3f}")


def signed_rank_p(x: np.ndarray) -> float:
    try:
        return float(stats.wilcoxon(x, alternative="greater").pvalue)
    except ValueError:
        return float("nan")


def unit_matrices(g: pd.DataFrame, cores: list[str]):
    v = g.pivot(index="unit", columns="core", values="vmin").reindex(columns=cores).dropna()
    d = g.pivot(index="unit", columns="core", values="dts").reindex(columns=cores).dropna()
    common = v.index.intersection(d.index)
    return v.loc[common].to_numpy(float), d.loc[common].to_numpy(float)


def tie_weights(a: np.ndarray) -> np.ndarray:
    mask = a == a.max(1, keepdims=True)
    return mask / mask.sum(1, keepdims=True)


def others_median(a: np.ndarray) -> np.ndarray:
    return np.column_stack([np.median(np.delete(a, j, 1), axis=1) for j in range(a.shape[1])])


def setter_table(g: pd.DataFrame, cores: list[str]) -> tuple[pd.DataFrame, dict]:
    V, D = unit_matrices(g, cores)
    n, k = V.shape
    hot_w, lim_w = tie_weights(D), tie_weights(V)
    agree = float((hot_w * lim_w).sum(1).mean())
    rng = np.random.default_rng(SEED)
    null = np.empty(N_PERM)
    for i in range(N_PERM):
        perm = rng.random((n, k)).argsort(1)
        null[i] = (hot_w * tie_weights(np.take_along_axis(V, perm, 1))).sum(1).mean()
    p_agree = float((np.sum(null >= agree) + 1) / (N_PERM + 1))
    d_vmin_hot = (hot_w * (V - others_median(V))).sum(1)    # hottest core's Vmin minus median Vmin of the other cores
    d_dts_lim = (lim_w * (D - others_median(D))).sum(1)     # Vmin-limiting core's DTS minus median DTS of the other cores
    rows = [
        ["Hottest core is also the Vmin-limiting core (share of units)", f"{agree:.1%}",
         f"chance = {1 / k:.1%}", f"permutation p = {pstr(p_agree)}"],
        ["Hottest core: Vmin minus median Vmin of the other cores (V)", f"{np.median(d_vmin_hot):+.4f}",
         f"{(d_vmin_hot > 0).mean():.1%} of units higher, {(d_vmin_hot < 0).mean():.1%} lower",
         f"Wilcoxon (>0) p = {pstr(signed_rank_p(d_vmin_hot))}"],
        ["Vmin-limiting core: DTS minus median DTS of the other cores (C)", f"{np.median(d_dts_lim):+.2f}",
         f"{(d_dts_lim > 0).mean():.1%} of units hotter, {(d_dts_lim < 0).mean():.1%} cooler",
         f"Wilcoxon (>0) p = {pstr(signed_rank_p(d_dts_lim))}"],
    ]
    table = pd.DataFrame(rows, columns=["Test (per unit, ties share credit)", "Median / value", "Detail", "Significance"])
    return table, dict(units=n, cores=k)


def per_core_table(g: pd.DataFrame, cores: list[str]) -> pd.DataFrame:
    V, D = unit_matrices(g, cores)
    hot_share, lim_share = tie_weights(D).mean(0), tie_weights(V).mean(0)
    rows = []
    for i, core in enumerate(cores):
        c = g[g.core == core]
        rho = stats.spearmanr(c.dts, c.vmin)
        rows.append({"Core": core, "Unit-cores": len(c), "Median DTS (C)": f"{c.dts.median():.1f}",
                     "P95 DTS (C)": f"{c.dts.quantile(.95):.1f}", "Median Vmin (V)": f"{c.vmin.median():.4f}",
                     "P95 Vmin (V)": f"{c.vmin.quantile(.95):.4f}",
                     "Hottest core in unit": f"{hot_share[i]:.1%}", "Vmin-limiting in unit": f"{lim_share[i]:.1%}",
                     "Spearman DTS vs Vmin": f"{rho.statistic:+.2f} (p {pstr(rho.pvalue)})"})
    return pd.DataFrame(rows)


def tukey_hi(x: np.ndarray | pd.Series) -> float:
    q1, q3 = np.percentile(x, [25, 75])
    return float(q3 + 1.5 * (q3 - q1))


def outlier_table(g: pd.DataFrame, cores: list[str]) -> pd.DataFrame:
    rows, tot = [], np.zeros((2, 2), int)
    tot_res = np.zeros((2, 2), int)

    def cell(label, dts_out, v_out, r_out, vmin, dts_fence, v_fence, r_fence):
        a, b = int((dts_out & v_out).sum()), int((dts_out & ~v_out).sum())
        c, d = int((~dts_out & v_out).sum()), int((~dts_out & ~v_out).sum())
        ar, br = int((dts_out & r_out).sum()), int((dts_out & ~r_out).sum())
        cr, dr = int((~dts_out & r_out).sum()), int((~dts_out & ~r_out).sum())
        n_out = a + b
        p_raw = stats.fisher_exact([[a, b], [c, d]], alternative="greater")[1] if n_out else float("nan")
        p_res = stats.fisher_exact([[ar, br], [cr, dr]], alternative="greater")[1] if n_out else float("nan")
        share = lambda x, y: f"{x / y:.1%}" if y else "n/a"
        med_o = f"{vmin[dts_out].median():.4f}" if n_out else "n/a"
        row = {"Core": label, "Unit-cores": len(vmin), "DTS outlier fence (C)": dts_fence,
               "DTS outliers": n_out,
               "of which Vmin outlier": f"{a} ({share(a, n_out)})",
               "Vmin outlier rate, other unit-cores": share(c, c + d),
               "Fisher p (raw Vmin)": pstr(p_raw),
               "of which FEM-adjusted Vmin outlier": f"{ar} ({share(ar, n_out)})",
               "FEM-adjusted rate, other unit-cores": share(cr, cr + dr),
               "Fisher p (FEM-adjusted)": pstr(p_res),
               "Median Vmin, DTS outliers (V)": med_o,
               "Median Vmin, others (V)": f"{vmin[~dts_out].median():.4f}"}
        return row, np.array([[a, b], [c, d]]), np.array([[ar, br], [cr, dr]])

    for core in cores:
        c = g[g.core == core].reset_index(drop=True)
        dts_f, v_f = tukey_hi(c.dts), tukey_hi(c.vmin)
        slope, icpt = np.polyfit(c.fem, c.vmin, 1)
        res = c.vmin - (slope * c.fem + icpt)
        r_f = tukey_hi(res)
        row, t, tr = cell(core, (c.dts > dts_f).to_numpy(), (c.vmin > v_f).to_numpy(), (res > r_f).to_numpy(),
                          c.vmin, f"> {dts_f:.1f}", v_f, r_f)
        rows.append(row)
        tot += t
        tot_res += tr
    (a, b), (cc, d) = tot
    (ar, br), (cr, dr) = tot_res
    n_out = a + b
    share = lambda x, y: f"{x / y:.1%}" if y else "n/a"
    rows.append({"Core": "All", "Unit-cores": int(tot.sum()), "DTS outlier fence (C)": "per core",
                 "DTS outliers": int(n_out), "of which Vmin outlier": f"{a} ({share(a, n_out)})",
                 "Vmin outlier rate, other unit-cores": share(cc, cc + d),
                 "Fisher p (raw Vmin)": pstr(stats.fisher_exact([[a, b], [cc, d]], alternative="greater")[1]) if n_out else "n/a",
                 "of which FEM-adjusted Vmin outlier": f"{ar} ({share(ar, n_out)})",
                 "FEM-adjusted rate, other unit-cores": share(cr, cr + dr),
                 "Fisher p (FEM-adjusted)": pstr(stats.fisher_exact([[ar, br], [cr, dr]], alternative="greater")[1]) if n_out else "n/a",
                 "Median Vmin, DTS outliers (V)": "", "Median Vmin, others (V)": ""})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------- figure
CORE_COLORS = ["#111111", "#7b2cbf", "#00875a", "#8a5a00"]   # dark, distinct from the RdYlBu heat scale
GLYPH = {"circle": "&#9679;", "square": "&#9632;", "diamond": "&#9670;", "triangle-up": "&#9650;"}
ELLIPSE_P = 0.90
HOT_C = 123.2          # DTS threshold for the 'hot' flag (C)
N_BUCKETS = 10         # FEM (UPM) quantile buckets for the hot-probability table


def ellipse_xy(x: np.ndarray, y: np.ndarray, prob: float = ELLIPSE_P, n: int = 120):
    mu, cov = np.array([x.mean(), y.mean()]), np.cov(x, y)
    w, vec = np.linalg.eigh(cov)
    r = np.sqrt(stats.chi2.ppf(prob, 2))
    t = np.linspace(0, 2 * np.pi, n)
    pts = (vec @ (np.sqrt(np.maximum(w, 0))[:, None] * r * np.vstack([np.cos(t), np.sin(t)]))).T + mu
    return pts[:, 0], pts[:, 1]


def vmin_step(v: pd.Series) -> float:
    u = np.unique(np.round(v.to_numpy(float), 4))
    d = np.diff(u)
    return float(d[d > 1e-6].min()) if (d > 1e-6).any() else 0.01


def figure(g: pd.DataFrame, kind: str, cores: list[str]) -> tuple[go.Figure, list[dict], float]:
    cfg = KINDS[kind]
    lo, hi = np.percentile(g.dts, [1, 99])
    step = vmin_step(g.vmin)
    fig, meta = go.Figure(), []
    for i, core in enumerate(cores):
        d = g[g.core == core]
        col, sym = CORE_COLORS[i % len(CORE_COLORS)], SYMBOLS[i % len(SYMBOLS)]
        fig.add_trace(go.Scattergl(
            x=d.fem.round(5).tolist(), y=d.vmin.round(4).tolist(), mode="markers", name=core, showlegend=False,
            marker=dict(symbol=sym, size=6, color=d.dts.tolist(), coloraxis="coloraxis", opacity=0.6,
                        line=dict(width=1, color=col)),
            customdata=np.column_stack([d.unit, d.lot, d.program, d.core, d.setter, d.dts, d.vmin, d.fem]).tolist(),
            hovertemplate="Unit %{customdata[0]}<br>Lot %{customdata[1]}<br>Program %{customdata[2]}"
                          "<br>Core %{customdata[3]}<br>Setter %{customdata[4]}"
                          "<br>DTS %{customdata[5]:.1f} C<br>Vmin %{customdata[6]:.4f} V"
                          "<br>FEM %{customdata[7]:.4f}<extra></extra>"))
        lr = stats.linregress(d.fem, d.vmin)
        xs = np.percentile(d.fem, [0.5, 99.5])
        fig.add_trace(go.Scatter(
            x=xs.round(5).tolist(), y=(lr.intercept + lr.slope * xs).round(5).tolist(), mode="lines",
            name=f"{core} fit", showlegend=False, line=dict(color=col, width=4),
            hovertemplate=(f"{core} linear fit<br>slope {lr.slope * 10:+.1f} mV per 0.01 FEM"
                           f"<br>r = {lr.rvalue:+.2f}, n = {len(d)}<extra></extra>")))
        ex, ey = ellipse_xy(d.fem.to_numpy(float), d.vmin.to_numpy(float))
        fig.add_trace(go.Scatter(x=ex.round(5).tolist(), y=ey.round(5).tolist(), mode="lines", name=f"{core} ellipse",
                                 showlegend=False, line=dict(color=col, width=3, dash="dash"), hoverinfo="skip"))
        meta.append(dict(core=core, color=col, glyph=GLYPH[sym], n=len(d), slope_mv=float(lr.slope * 10),
                         r=float(lr.rvalue)))
    axis = dict(tickfont=dict(size=13), showgrid=True, gridcolor="#e3e6ea", zeroline=False, showline=True,
                mirror=True, linecolor="#999")
    fig.update_layout(
        template="plotly_white", height=800, hovermode="closest",
        title=dict(text=f"{cfg['label']} - ILAS Vmin at {cfg['freq']} GHz vs CDIE FEM, coloured by DTS (Classhot)",
                   font=dict(size=18)),
        xaxis=dict(title=dict(text="CDIE FEM  (UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U5 / 9154)",
                              font=dict(size=14)), **axis),
        yaxis=dict(title=dict(text=f"ILAS Vmin at {cfg['freq']} GHz (V)", font=dict(size=14)), **axis),
        coloraxis=dict(colorscale="RdYlBu_r", cmin=float(lo), cmax=float(hi),
                       colorbar=dict(title=dict(text="DTS (C), P1-P99", side="right"), thickness=18, len=0.9)),
        showlegend=False, margin=dict(t=60, b=70, l=80, r=20))
    return fig, meta, step


def core_residuals(d: pd.DataFrame) -> np.ndarray:
    """Vmin residual (mV) of the per-core linear fit Vmin ~ FEM, i.e. the line drawn on the main graph."""
    slope, icpt = np.polyfit(d.fem, d.vmin, 1)
    return ((d.vmin - (slope * d.fem + icpt)) * 1000.0).to_numpy(float)


def dts_step(g: pd.DataFrame) -> float:
    u = np.unique(g.dts.round(3))
    d = np.diff(u)
    return float(d[d > 1e-6].min()) if (d > 1e-6).any() else 0.5


def residual_figure(g: pd.DataFrame, kind: str, cores: list[str]) -> tuple[go.Figure, str]:
    cfg = KINDS[kind]
    fig, notes = go.Figure(), []
    for i, core in enumerate(cores):
        d = g[g.core == core].reset_index(drop=True)
        res = core_residuals(d)
        col, sym = CORE_COLORS[i % len(CORE_COLORS)], SYMBOLS[i % len(SYMBOLS)]
        fig.add_trace(go.Scattergl(
            x=d.dts.tolist(), y=np.round(res, 3).tolist(), mode="markers", name=core, showlegend=False,
            marker=dict(symbol=sym, size=6, color=col, opacity=0.6, line=dict(width=0.5, color="white")),
            customdata=np.column_stack([d.unit, d.core, d.dts, d.vmin, d.fem, np.round(res, 2)]).tolist(),
            hovertemplate="Unit %{customdata[0]}<br>Core %{customdata[1]}<br>DTS %{customdata[2]:.1f} C"
                          "<br>Vmin %{customdata[3]:.4f} V<br>FEM %{customdata[4]:.4f}"
                          "<br>Residual %{customdata[5]:+.1f} mV<extra></extra>"))
        lr = stats.linregress(d.dts, res)
        rho = stats.spearmanr(d.dts, res)
        xs = np.percentile(d.dts, [0.5, 99.5])
        fig.add_trace(go.Scatter(
            x=xs.tolist(), y=(lr.intercept + lr.slope * xs).round(3).tolist(), mode="lines", name=f"{core} trend",
            showlegend=False, line=dict(color=col, width=4),
            hovertemplate=f"{core} trend<br>{lr.slope:+.2f} mV per C of DTS<br>Spearman {rho.statistic:+.2f}"
                          f", n = {len(d)}<extra></extra>"))
        notes.append(f"<span style='color:{col}'><b>{core}</b></span> {lr.slope:+.2f} mV/C, Spearman {rho.statistic:+.2f} (p {html.escape(pstr(rho.pvalue))})")
    axis = dict(tickfont=dict(size=12), showgrid=True, gridcolor="#e3e6ea", zeroline=False, showline=True,
                mirror=True, linecolor="#999")
    fig.add_hline(y=0, line=dict(color="#555", width=1.5))
    fig.add_vline(x=HOT_C, line=dict(color="#c0392b", width=2, dash="dot"),
                  annotation_text=f"{HOT_C:g} C", annotation_position="top", annotation_font=dict(color="#c0392b", size=12))
    fig.update_layout(
        template="plotly_white", height=460, hovermode="closest", showlegend=False, margin=dict(t=50, b=60, l=80, r=20),
        title=dict(text=f"{cfg['label']} - Vmin residual vs core temperature (residual of the Vmin-vs-FEM fit above)", font=dict(size=15)),
        xaxis=dict(title=dict(text="DTS of that core (C)  -  ILAS MaxDTS_C of the Vmin-setting instance", font=dict(size=13)), **axis),
        yaxis=dict(title=dict(text="Vmin residual (mV)  (+ = Vmin above its FEM-predicted value)", font=dict(size=13)), **axis))
    return fig, " &nbsp;|&nbsp; ".join(notes)


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return c - h, c + h


def hot_by_fem_table(g: pd.DataFrame, cores: list[str]) -> tuple[str, str]:
    """P(DTS > HOT_C) per FEM (UPM) quantile bucket; returns (html table, trend sentence)."""
    d = g.copy()
    d["hot"] = d.dts > HOT_C
    d["bucket"] = pd.qcut(d.fem, N_BUCKETS, labels=False, duplicates="drop")
    k = int(d.bucket.max()) + 1
    overall = d.hot.mean()
    pmax = max(d.groupby("bucket").hot.mean().max(), 1e-9)
    shade = lambda p: f"background:rgba(214,69,65,{0.08 + 0.72 * min(p / pmax, 1):.2f})" if np.isfinite(p) else ""
    head = ("<th>FEM quantile</th><th>FEM range</th><th>Unit-cores</th>"
            f"<th>Hot (DTS &gt; {HOT_C:g} C)</th><th>P(hot)</th><th>95% CI</th><th>Lift vs all</th>"
            + "".join(f"<th>P(hot) {c}</th>" for c in cores) + "<th>Units with &ge;1 hot core</th>")
    rows = []
    for b in range(k):
        s = d[d.bucket == b]
        n, h = len(s), int(s.hot.sum())
        p = h / n if n else float("nan")
        lo, hi = wilson(h, n)
        ux = s.groupby("unit").hot.any()
        per = "".join(
            f"<td style='{shade(s[s.core == c].hot.mean())}'>{s[s.core == c].hot.mean():.1%}</td>" if (s.core == c).any() else "<td>n/a</td>"
            for c in cores)
        tag = " (lowest FEM)" if b == 0 else (" (highest FEM)" if b == k - 1 else "")
        rows.append(f"<tr><td>Q{b + 1}{tag}</td><td>{s.fem.min():.4f} - {s.fem.max():.4f}</td><td>{n}</td><td>{h}</td>"
                    f"<td style='{shade(p)}'><b>{p:.1%}</b></td><td>{lo:.1%} - {hi:.1%}</td><td>{(p / overall if overall else float('nan')):.2f}x</td>"
                    f"{per}<td>{int(ux.sum())} / {len(ux)} ({ux.mean():.1%})</td></tr>")
    ua = d.groupby("unit").hot.any()
    allp = "".join(f"<td>{d[d.core == c].hot.mean():.1%}</td>" for c in cores)
    lo, hi = wilson(int(d.hot.sum()), len(d))
    rows.append(f"<tr style='font-weight:600;border-top:2px solid #999'><td>All</td><td>{d.fem.min():.4f} - {d.fem.max():.4f}</td>"
                f"<td>{len(d)}</td><td>{int(d.hot.sum())}</td><td>{overall:.1%}</td><td>{lo:.1%} - {hi:.1%}</td><td>1.00x</td>{allp}"
                f"<td>{int(ua.sum())} / {len(ua)} ({ua.mean():.1%})</td></tr>")
    # Cochran-Armitage trend over the ordered buckets, and rank correlation of FEM with the hot flag
    cnt = d.groupby("bucket").hot.agg(["size", "sum"]).sort_index()
    t = np.arange(1, k + 1, dtype=float)
    N, pbar = cnt["size"].sum(), overall
    var = pbar * (1 - pbar) * (cnt["size"] @ t**2 - (cnt["size"] @ t) ** 2 / N)
    z = float((t @ (cnt["sum"] - cnt["size"] * pbar)) / np.sqrt(var)) if var > 0 else float("nan")
    p_trend = float(2 * stats.norm.sf(abs(z))) if np.isfinite(z) else float("nan")
    rho = stats.spearmanr(d.fem, d.hot.astype(float))
    trend = (f"Cochran-Armitage trend across FEM quantiles: z = {z:+.2f}, p = {html.escape(pstr(p_trend))} "
             f"({'hot share rises' if z > 0 else 'hot share falls'} with FEM); Spearman FEM vs hot flag = {rho.statistic:+.3f} (p {html.escape(pstr(rho.pvalue))}).")
    return f"<table class='tbl'><tr>{head}</tr>{''.join(rows)}</table>", trend


CTL_JS = """
function initCtl(divId, ctlId, step, resId, dstep){
  const gd=document.getElementById(divId), ctl=document.getElementById(ctlId);
  const rd=resId?document.getElementById(resId):null, rawx=[], rpts=[];
  const n=gd.data.length/3, raw=[];
  for(let i=0;i<n;i++) raw.push(Array.from(gd.data[3*i].y));
  if(rd){ for(let i=0;i<n;i++){ rawx.push(Array.from(rd.data[2*i].x)); rpts.push(2*i); } }
  const q=s=>ctl.querySelector(s), qa=s=>Array.from(ctl.querySelectorAll(s));
  function jit(i,k){ const h=Math.imul(k+1,2654435761)^Math.imul(i+7,40503); return (((h>>>0)%10000)/10000-0.5)*0.8*step; }
  function visibility(){
    const vis=[], idx=[];
    for(let i=0;i<n;i++){
      const on=q('[data-core="'+i+'"]').checked;
      [q('.l-pts').checked,q('.l-fit').checked,q('.l-ell').checked].forEach((lay,j)=>{ vis.push(on&&lay); idx.push(3*i+j); });
    }
    Plotly.restyle(gd,{visible:vis},idx);
    if(rd){ const rv=[], ri=[];
      for(let i=0;i<n;i++){ const on=q('[data-core="'+i+'"]').checked; rv.push(on&&q('.l-pts').checked, on&&q('.l-fit').checked); ri.push(2*i,2*i+1); }
      Plotly.restyle(rd,{visible:rv},ri); }
  }
  function jitter(){
    const on=q('.o-jit').checked, ys=[], idx=[];
    for(let i=0;i<n;i++){ ys.push(on?raw[i].map((v,k)=>v+jit(i,k)):raw[i]); idx.push(3*i); }
    Plotly.restyle(gd,{y:ys},idx);
    if(rd){ const xs=[], xi=[];
      for(let i=0;i<n;i++){ xs.push(on?rawx[i].map((v,k)=>v+jit(i+3,k)*dstep/step):rawx[i]); xi.push(2*i); }
      Plotly.restyle(rd,{x:xs},xi); }
  }
  const pts=Array.from({length:n},(_,i)=>3*i);
  qa('[data-core],.l-pts,.l-fit,.l-ell').forEach(e=>e.addEventListener('change',visibility));
  q('.o-jit').addEventListener('change',jitter);
  q('.o-size').addEventListener('input',e=>{q('.v-size').textContent=e.target.value;Plotly.restyle(gd,{'marker.size':+e.target.value},pts);if(rd)Plotly.restyle(rd,{'marker.size':+e.target.value},rpts);});
  q('.o-op').addEventListener('input',e=>{q('.v-op').textContent=e.target.value;Plotly.restyle(gd,{'marker.opacity':+e.target.value},pts);if(rd)Plotly.restyle(rd,{'marker.opacity':+e.target.value},rpts);});
  q('.b-all').addEventListener('click',()=>{qa('[data-core]').forEach(e=>e.checked=true);visibility();});
  q('.b-none').addEventListener('click',()=>{qa('[data-core]').forEach(e=>e.checked=false);visibility();});
  jitter();
}
"""


def controls_html(kind: str, meta: list[dict], step: float) -> str:
    cores = "".join(
        f"<label class='core'><input type='checkbox' data-core='{i}' checked>"
        f"<span class='sw' style='background:{m['color']}'></span>"
        f"<b>{m['core']}</b> <span class='gl' style='color:{m['color']}'>{m['glyph']}</span>"
        f"<span class='st'>n={m['n']} &middot; fit {m['slope_mv']:+.1f} mV/0.01 FEM &middot; r={m['r']:+.2f}</span></label>"
        for i, m in enumerate(meta))
    return (f"<div class='ctl' id='ctl_{kind}'><div class='row'><span class='lab'>Cores</span>{cores}"
            f"<button class='b-all'>All</button><button class='b-none'>None</button></div>"
            f"<div class='row'><span class='lab'>Layers</span>"
            f"<label><input type='checkbox' class='l-pts' checked> Points (fill = DTS, outline = core)</label>"
            f"<label><input type='checkbox' class='l-fit' checked> Linear fit (solid)</label>"
            f"<label><input type='checkbox' class='l-ell' checked> {int(ELLIPSE_P * 100)}% density ellipse (dashed)</label></div>"
            f"<div class='row'><span class='lab'>Display</span>"
            f"<label><input type='checkbox' class='o-jit' checked> Spread Vmin steps vertically (display only, "
            f"&plusmn;{0.4 * step * 1000:.0f} mV; hover shows true value)</label>"
            f"<label>Marker size <input type='range' class='o-size' min='2' max='14' value='6'> <span class='v-size'>6</span></label>"
            f"<label>Opacity <input type='range' class='o-op' min='0.1' max='1' step='0.05' value='0.6'> <span class='v-op'>0.6</span></label></div>"
            f"</div>")


# ----------------------------------------------------------------------------- html
CSS = """
body{font-family:Segoe UI,Arial,sans-serif;margin:0;color:#222;background:#f6f7f9}
header{background:#1b2a41;color:#fff;padding:16px 32px} header h1{margin:0;font-size:21px}
header p{margin:4px 0 0;font-size:13px;opacity:.85}
section{background:#fff;margin:18px 32px;padding:14px 22px;border-radius:6px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
h2{margin:0 0 8px;font-size:18px;border-bottom:2px solid #1b2a41;padding-bottom:5px} h3{margin:16px 0 4px;font-size:14px}
.tbl{border-collapse:collapse;font-size:12px;margin:4px 0 10px} .tbl th{background:#eef1f5;text-align:left;padding:4px 8px}
.tbl td{padding:3px 8px;border-top:1px solid #eee}
.ctl{background:#f1f4f8;border:1px solid #d5dbe3;border-radius:6px;padding:8px 12px;margin:6px 0 8px;font-size:13px}
.ctl .row{display:flex;flex-wrap:wrap;gap:6px 18px;align-items:center;margin:3px 0} .ctl .lab{font-weight:600;min-width:56px;color:#1b2a41}
.ctl label{cursor:pointer;display:inline-flex;align-items:center;gap:5px} .ctl .sw{width:14px;height:4px;display:inline-block;border-radius:2px}
.ctl .gl{font-size:15px} .ctl .st{color:#555;font-size:12px} .ctl button{padding:2px 10px;border:1px solid #9aa7b8;background:#fff;border-radius:4px;cursor:pointer}
.note{font-size:12px;color:#555;line-height:1.5;margin:4px 0}
"""


def table_html(df: pd.DataFrame) -> str:
    return df.to_html(index=False, classes="tbl", border=0, escape=True)


def build_html(long: pd.DataFrame, log: dict, files: list[str]) -> str:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    progs = (long.drop_duplicates("unit").groupby(["file", "program"]).size().rename("units").reset_index())
    prog_table = table_html(progs.rename(columns={"file": "Class TP file", "program": "Program (CLASSHOT)"}))
    file_rows = pd.DataFrame([{"File": k, "Rows": v["rows"], "No CLASSHOT record": v["no_classhot"],
                               "Engineering variant (X##)": v["engineering"], "Kept": v["kept"]}
                              for k, v in log["files"].items()])
    parts = [f"<!doctype html><html><head><meta charset='utf-8'><title>Vmin vs CDIE FEM coloured by DTS - NVLAX 25M+ Classhot</title>"
             f"<style>{CSS}</style><script>{CTL_JS}</script></head><body><header><h1>NVLAX 25M and later - Classhot Vmin vs CDIE FEM, coloured by DTS</h1>"
             f"<p>Generated {stamp}. Source: By-Class-TP-final ({', '.join(files)}). {log['units']} Classhot units after keeping the latest "
             f"record per VISUAL_ID ({log['duplicate_rows_dropped']} older duplicate rows dropped).</p></header>"]
    first = True
    for kind, cfg in KINDS.items():
        g = long[long.kind == kind]
        if g.empty:
            parts.append(f"<section><h2>{cfg['label']}</h2><p>No data.</p></section>")
            continue
        cores = sorted(g.core.unique(), key=lambda c: int(c[1:]))
        fig, meta_c, step = figure(g, kind, cores)
        rfig, res_notes = residual_figure(g, kind, cores)
        hot_html, hot_trend = hot_by_fem_table(g, cores)
        dstep = dts_step(g)
        div = (controls_html(kind, meta_c, step)
               + fig.to_html(full_html=False, include_plotlyjs=True if first else False, div_id=f"plot_{kind}")
               + rfig.to_html(full_html=False, include_plotlyjs=False, div_id=f"res_{kind}")
               + f"<p class='note'>Residual trend per core (least-squares of residual on DTS): {res_notes}. "
                 f"Residual = Vmin minus the per-core line of the main graph. Dotted red line = {HOT_C:g} C. "
                 f"Core tick boxes, layer, size, opacity and spread options above the main graph also drive this graph.</p>"
               + f"<script>window.addEventListener('load',function(){{initCtl('plot_{kind}','ctl_{kind}',{step},'res_{kind}',{dstep});}});</script>")
        first = False
        agree_tbl, meta = setter_table(g, cores)
        parts.append(f"<section><h2>{cfg['label']} - {cfg['freq']} GHz</h2>{div}"
                     f"<p class='note'>{len(g)} unit-cores from {g.unit.nunique()} units; {meta['units']} units have all "
                     f"{meta['cores']} cores and enter the per-unit tests. Marker shape and outline colour = core; fill colour = ILAS MaxDTS_C of the instance that set the Vmin, "
                     f"clipped to P1-P99 ({np.percentile(g.dts, 1):.1f} to {np.percentile(g.dts, 99):.1f} C). Solid line = per-core least-squares fit of Vmin on FEM; dashed ellipse = per-core {int(ELLIPSE_P*100)}% Gaussian density ellipse (mean and covariance of FEM and Vmin). Tick the cores above the plot to isolate them.</p>"
                     f"<h3>Is the hottest core the Vmin setter, and does it run hotter / at higher Vmin than its neighbours?</h3>"
                     f"{table_html(agree_tbl)}"
                     f"<h3>Chance of running hot (DTS &gt; {HOT_C:g} C) per FEM (UPM) quantile bucket</h3>{hot_html}"
                     f"<p class='note'>Buckets are {N_BUCKETS} equal-count quantiles of CDIE FEM (UPM / 9154) over the plotted unit-cores; Q1 = lowest FEM. "
                     f"P(hot) = share of unit-cores whose DTS is above {HOT_C:g} C, with a Wilson 95% CI; lift = P(hot) / overall P(hot); cell shading scales with P(hot). "
                     f"Cores of one unit usually share the same DTS reading and the same FEM, so unit-cores are not independent: read the CI as optimistic and use the per-unit column as a cross-check. {hot_trend}</p>"
                     f"<h3>Per core</h3>{table_html(per_core_table(g, cores))}"
                     f"<h3>Do the overheating outlier unit-cores have outlier Vmin?</h3>{table_html(outlier_table(g, cores))}"
                     f"<p class='note'>Outlier = above Q3 + 1.5 x IQR, computed per core over all plotted units. DTS is quantised, so the fence can sit on a plateau. "
                     f"'FEM-adjusted' repeats the Vmin test on the residual of a per-core linear fit of Vmin against CDIE FEM, so a Vmin outlier is not simply a slow-FEM unit. "
                     f"Fisher p is one-sided (DTS outliers more often Vmin outliers than the other unit-cores). All results are associations, not proof of cause.</p></section>")
    parts.append(f"<section><h2>Data scope</h2>{table_html(file_rows)}{prog_table}"
                 f"<p class='note'>CLASSHOT only: rows without Program Name_CLASSHOT (other 6248 subflows) and engineering programs (ending X##) are excluded. "
                 f"Where a core has more than one valid ILAS instance at the frequency, the instance with the highest Vmin is used and its DTS is shown. "
                 f"Vmin outside {VMIN_VALID[0]}-{VMIN_VALID[1]} V, or missing FEM / DTS, is excluded. CRFCT columns are empty in these files, so Core is CR only. "
                 f"Per-unit ties (DTS is quantised) share credit equally. Permutation test: Vmin shuffled across the cores of each unit, {N_PERM} times.</p></section>")
    parts.append("</body></html>")
    return "".join(parts)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", nargs="+", default=FILES)
    ap.add_argument("--out-dir", type=Path, default=OUT_DIR)
    a = ap.parse_args()
    df, colmap, log = load(a.files)
    long = build_long(df, colmap)
    for kind in KINDS:
        g = long[long.kind == kind]
        print(kind, "unit-cores", len(g), "units", g.unit.nunique(), "DTS", g.dts.min(), g.dts.max(),
              "Vmin", round(g.vmin.min(), 4), round(g.vmin.max(), 4), "FEM", round(g.fem.min(), 4), round(g.fem.max(), 4))
    for k, v in log["files"].items():
        print(k, v)
    print("units after latest-per-unit:", log["units"], "dups dropped:", log["duplicate_rows_dropped"])
    a.out_dir.mkdir(parents=True, exist_ok=True)
    out = a.out_dir / f"vmin_vs_cdie_fem_dts_heat_25M_plus_classhot_{datetime.now():%Y%m%d_%H%M%S}.html"
    if out.exists():
        raise FileExistsError(out)
    out.write_text(build_html(long, log, a.files), encoding="utf-8")
    print("wrote", out, out.stat().st_size)


if __name__ == "__main__":
    main()
