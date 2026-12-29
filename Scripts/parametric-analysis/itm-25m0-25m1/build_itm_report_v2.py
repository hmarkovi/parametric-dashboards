"""Classhot vs Classcold VF comparison + ITD model summary + ITD model review (25M0 + 25M1).
v2 = v1 plus model-implied Classcold line, 'ITD model review' tab (scorecard, refit, what-if).
Run after build_cold_vf.py. Output: report\\ITM_hot_vs_cold_VF_<date>_v2.html and CSVs (v1 files untouched).
"""
import json
import re
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs
from plotly.subplots import make_subplots

RUN = Path(r"R:\Products\NVL\NVL-AX\Analysis\ITM_25M0_25M1\run_20261226")
WEEKLY = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final")
REP = RUN / "report"
REP.mkdir(exist_ok=True)
STAMP = date.today().strftime("%Y%m%d")
T_HOT, T_COLD = 100.0, -5.0          # CLASSHOT 100C, CSM -5C (device-tracking probe, status notes)
DT = T_HOT - T_COLD
ITD_COL = "DS-IN-NA-GSDS_D_S::UPS_ITD_MODEL_CLASSHOT_Original"

# Assumed (inference, not sourced) mapping model domain -> ILAS domain classes.
# Evidence: phase2_mapping.strict.json UPM die groups (HUB group = SAQ/SAC/SACD/SAME/SAN/SAPS/SAIOC + NPU(SADPU,SAVPU);
# LPATOM = SA-Atom = SAAT). Confidence: high = same name / obvious; medium = die-group inference; low = weak.
MODEL_MAP = {
    "IA": ["CR", "CRFCT"],
    "AT": ["AT"],
    "GT": ["GT", "GTVPG"],
    "CCF": ["CCF"],
    "LPATOM": ["SAAT"],
    "HUB": ["SAQ", "SAC", "SACD", "SAME", "SAN", "SAPS", "SAIOC", "SADPU", "SAVPU"],
}
MAP_CONF = {"CR": "medium", "CRFCT": "low", "AT": "high", "GT": "high", "GTVPG": "medium", "CCF": "high",
            "SAAT": "medium", "SAQ": "medium", "SAC": "medium", "SACD": "medium", "SAME": "medium", "SAN": "medium",
            "SAPS": "medium", "SAIOC": "medium", "SADPU": "low", "SAVPU": "low"}
ILAS_TO_MODEL = {c: m for m, cs in MODEL_MAP.items() for c in cs}

# Review criteria (editable)
TOL_SF10 = 5.0        # % of points with shortfall >= 10 mV tolerated
TOL_SF0 = 25.0        # % of points with any shortfall tolerated before 'Marginal'
OVER_MARGIN_MV = 20.0  # median margin above which the model is 'Over-guard-banded'
SF_EPS_MV = 0.5       # tolerance for 'any shortfall' (Vmin steps are 10 mV)
SF_BIG_MV = 10.0      # 'big shortfall' threshold
Q_TARGETS = {"q95": 0.95, "q99": 0.99}   # protective refit quantiles of (cold - hot)
FILE_TAG = "_v2"

# ---------------------------------------------------------------- manifest / hot
man = pd.read_csv(
    RUN / "cohort" / "cohort_manifest_classhot_25M0_25M1.csv",
    dtype=str,
    usecols=["COHORT", "SRC_FILE", "SRC_ROW", "VISUAL_ID", "Lot_CLASSHOT", "Program Name_CLASSHOT",
             "LOTS End Date Time_CLASSHOT", ITD_COL, "HAS_6248_CSM", "Lot_6248_CSM"],
)
man["SRC_ROW"] = man["SRC_ROW"].astype(int)
print("manifest rows", len(man))

parts = []
upm_meta = {}
for cohort, fn in (("25M0", "NVLAX62A0H25M0.csv"), ("25M1", "NVLAX62A0H25M1.csv")):
    hdr = pd.read_csv(WEEKLY / fn, nrows=0, encoding="utf-8-sig").columns
    il = [c for c in hdr if c.startswith("ILAS_") and c.endswith("_Vmin")]
    upm = [c for c in hdr if c.startswith("UPM_") and ("FULLDIE" in c or "_0950_MED" in c)]
    use = ["VISUAL_ID", "Lot_CLASSHOT", "Program Name_CLASSHOT"] + il + upm
    df = pd.read_csv(WEEKLY / fn, usecols=use, encoding="utf-8-sig", low_memory=False)
    sel = man[man["SRC_FILE"] == fn]
    df = df.iloc[(sel["SRC_ROW"] - 2).values].copy()
    assert (df["VISUAL_ID"].values == sel["VISUAL_ID"].values).all(), "row alignment"
    df["COHORT"] = cohort
    df["LOTS End"] = sel["LOTS End Date Time_CLASSHOT"].values
    df["ITD_ORIG"] = sel[ITD_COL].values
    df["HAS_CSM_MANIFEST"] = sel["HAS_6248_CSM"].values
    parts.append(df)
    upm_meta[cohort] = upm
hot = pd.concat(parts, ignore_index=True)
ILAS_COLS = [c for c in hot.columns if c.startswith("ILAS_") and c.endswith("_Vmin")]
UPM_COLS = sorted(set(upm_meta["25M0"]) | set(upm_meta["25M1"]))
hot = hot.rename(columns={"Lot_CLASSHOT": "Lot", "Program Name_CLASSHOT": "Program"})
for c in ILAS_COLS:
    hot[c] = pd.to_numeric(hot[c], errors="coerce")
KEY = ["VISUAL_ID", "Lot", "Program"]
dups = int(hot.duplicated(KEY).sum())
hot = hot.drop_duplicates(KEY, keep="first").reset_index(drop=True)
hot["uid"] = np.arange(len(hot))
print("hot rows (unique VID+lot+program)", len(hot), "duplicates dropped", dups)
hot["has_ilas"] = hot[ILAS_COLS].notna().any(axis=1)

PRE = re.compile(r"(.+?)_(F\d+|FMIN)_(?:Flow(\w+?)_)?Freq([0-9.]+)_C(\d+)$")


def parse_prefix(p):
    m = PRE.match(p)
    if not m:
        return None
    dom, corner, flow, freq, core = m.groups()
    return dom, re.sub(r"\d+$", "", dom), corner, float(freq)


pm = {}
for c in ILAS_COLS:
    pr = c[5:-5]
    r = parse_prefix(pr)
    if r:
        pm[pr] = r

hl = hot.melt(id_vars=["uid"], value_vars=ILAS_COLS, var_name="col", value_name="vh").dropna(subset=["vh"])
hl["prefix"] = hl["col"].str[5:-5]
hl = hl.drop(columns="col")

# ---------------------------------------------------------------- cold
cold = pd.read_parquet(RUN / "classcold" / "cold_vf_per_instance_max.parquet")
cold = cold.rename(columns={"LOTFROMFS": "Lot"})
# cold prefix parse (cold file has Domain etc.; keep same prefix text as hot)
for p in cold["Prefix"].unique():
    if p not in pm:
        r = parse_prefix(p)
        if r:
            pm[p] = r
cold_sess = cold.drop_duplicates(KEY)[KEY]
m_sess = hot[KEY + ["uid"]].merge(cold_sess, on=KEY, how="inner")
print("hot rows with cold session", len(m_sess), "units", m_sess["VISUAL_ID"].nunique())
cl = cold.merge(m_sess[KEY + ["uid"]], on=KEY, how="inner")[["uid", "Prefix", "Vmin"]].rename(columns={"Prefix": "prefix", "Vmin": "vc"})
cold_unmatched_sessions = int(len(cold_sess) - len(m_sess))

P = hl.merge(cl, on=["uid", "prefix"], how="inner")
paired_uids = set(P["uid"])
hot["paired"] = hot["uid"].isin(paired_uids)
hot["has_cold_session"] = hot["uid"].isin(set(m_sess["uid"]))
print("paired sessions (>=1 matching point)", len(paired_uids), "points", len(P))

for df in (hl, P, cl):
    df["dom"] = df["prefix"].map(lambda p: pm[p][0] if p in pm else None)
    df["cls"] = df["prefix"].map(lambda p: pm[p][1] if p in pm else None)
    df["corner"] = df["prefix"].map(lambda p: pm[p][2] if p in pm else None)
    df["freq"] = df["prefix"].map(lambda p: pm[p][3] if p in pm else None)

# ---------------------------------------------------------------- ITD model table
rows = []
for r in hot[["uid", "COHORT", "Program", "ITD_ORIG", "paired"]].itertuples(index=False):
    if not isinstance(r.ITD_ORIG, str) or not r.ITD_ORIG.strip():
        continue
    for dm in r.ITD_ORIG.split("_"):
        if ":" not in dm:
            continue
        d, body = dm.split(":", 1)
        segs = body.split("%")
        rows.append((r.uid, r.COHORT, r.Program, d, body, len(segs), r.paired))
M = pd.DataFrame(rows, columns=["uid", "COHORT", "Program", "domain", "model", "nseg", "paired"])
model_units = M["uid"].nunique()


def seg_fields(seg):
    f = seg.split("^")
    return dict(vstart=f[0], slope=f[1], vcutoff=f[2], tcutoff=f[3], allowNegativeItd=f[4] if len(f) > 4 else "")


mt = (M.groupby(["domain", "model"]).agg(units=("uid", "nunique"), paired_units=("paired", "sum"),
                                         programs=("Program", lambda s: ", ".join(sorted(set(s))))).reset_index())
mt["nseg"] = mt["model"].str.count("%") + 1
mt = mt.sort_values(["domain", "units"], ascending=[True, False])
mt["paired_units"] = mt["paired_units"].astype(int)
mt.to_csv(REP / f"itd_model_per_domain{FILE_TAG}.csv", index=False)
# dominant model per domain
dom_model = {}
for d, g in mt.groupby("domain"):
    top = g.sort_values("units", ascending=False).iloc[0]
    dom_model[d] = dict(model=top["model"], segs=[seg_fields(s) for s in top["model"].split("%")],
                        n_variants=int(len(g)), units=int(top["units"]), total_units=int(g["units"].sum()))

# ---------------------------------------------------------------- model-implied cold Vmin (formula is an INFERENCE)
# ITD(V) = slope * (vcutoff - V) * (tcutoff - T_cold); predicted cold Vmin = hot Vmin + ITD.
# Two-line models: first line below the crossover, second above (as documented); crossover = vstart of line 2 when >= 0,
# else the intersection of the two lines. allowNegativeItd = FALSE -> ITD clamped at >= 0.
LINES = {}
for d, info in dom_model.items():
    LINES[d] = [dict(vstart=float(s["vstart"]), slope=float(s["slope"]), vcut=float(s["vcutoff"]), tcut=float(s["tcutoff"]),
                     neg=str(s["allowNegativeItd"]).strip().upper() == "TRUE") for s in info["segs"]]


def crossover(L):
    if len(L) < 2:
        return None
    a, b = L[0], L[1]
    if b["vstart"] >= 0:
        return b["vstart"]
    if abs(b["slope"] - a["slope"]) < 1e-12:
        return None
    return (b["slope"] * b["vcut"] - a["slope"] * a["vcut"]) / (b["slope"] - a["slope"])


XO = {d: crossover(L) for d, L in LINES.items()}


def itd_model(v, d, rule="B"):
    """ITD (V) added to Classhot Vmin to get the model-implied Classcold Vmin. rule B = documented (line1 below / line2 above
    crossover); rule A = max of both lines (sanity alternative); rule N = no ITD."""
    v = np.asarray(v, float)
    if rule == "N":
        return np.zeros_like(v)
    L = LINES[d]

    def ln(l):
        return l["slope"] * (l["vcut"] - v) * (l["tcut"] - T_COLD)

    if len(L) == 1 or XO[d] is None:
        out = ln(L[0])
    elif rule == "A":
        out = np.maximum(ln(L[0]), ln(L[1]))
    else:
        out = np.where(v < XO[d], ln(L[0]), ln(L[1]))
    if not L[0]["neg"]:
        out = np.maximum(out, 0.0)
    return out

# ---------------------------------------------------------------- aggregation for the VF tab
INST_ALL = "ALL"


def fk_label(corner, freq):
    return f"{corner} {freq:.3f}"


def stats_by(df, val, group_cols):
    g = df.groupby(group_cols)[val]
    return g.agg(["mean", "std", "count"]).reset_index()


def per_unit_max(df, val, by_inst):
    keys = ["uid", "cls", "corner", "freq"] + (["dom"] if by_inst else [])
    return df.groupby(keys, as_index=False)[val].max()


def fit_itd(vh, dv):
    n = len(vh)
    out = dict(n=int(n))
    if n < 30:
        return out
    x = np.asarray(vh, float)
    y = np.asarray(dv, float)
    out["median_dV_mV"] = float(np.median(y) * 1000)
    out["slope_all_V_per_C"] = float(np.median(y) / DT)
    out["frac_negative"] = float((y < 0).mean())
    A = np.c_[np.ones(n), x]
    b1, *_ = np.linalg.lstsq(A, y, rcond=None)
    sse1 = float(((y - A @ b1) ** 2).sum())
    out["line_slope_dV_per_V"] = float(b1[1])
    best = None
    for bp in np.quantile(x, np.linspace(0.10, 0.90, 33)):
        if (x < bp).sum() < 0.10 * n or (x >= bp).sum() < 0.10 * n:
            continue
        A2 = np.c_[np.ones(n), x, np.maximum(x - bp, 0)]
        b2, *_ = np.linalg.lstsq(A2, y, rcond=None)
        sse2 = float(((y - A2 @ b2) ** 2).sum())
        if best is None or sse2 < best[0]:
            best = (sse2, float(bp), b2)
    if best:
        sse2, bp, b2 = best
        out["break_V"] = bp
        out["hinge_gain"] = 1 - sse2 / sse1 if sse1 > 0 else 0.0
        out["seg1"] = [float(b2[0]), float(b2[1])]                   # dV = a + b*V for V<bp
        out["seg2_slope"] = float(b2[1] + b2[2])                     # dV slope per V for V>=bp
        lo, hi = x < bp, x >= bp
        out["slope_low_V_per_C"] = float(np.median(y[lo]) / DT)
        out["slope_high_V_per_C"] = float(np.median(y[hi]) / DT)
        # zero crossing of fitted hinge inside data range
        xs = np.linspace(x.min(), x.max(), 400)
        fy = b2[0] + b2[1] * xs + b2[2] * np.maximum(xs - bp, 0)
        sg = np.where(np.sign(fy[:-1]) != np.sign(fy[1:]))[0]
        out["zero_cross_V"] = float(xs[sg[0]]) if len(sg) else None
        out["hinge_curve"] = [[float(a), float(c)] for a, c in zip(xs[::8], fy[::8])]
    return out


VF = {}
FIT_ROWS = []
DELTA = {}
UP_LIST = []
classes = sorted(set(P["cls"].dropna()) | set(hl["cls"].dropna()))
for cls in classes:
    insts = sorted(set(hl.loc[hl["cls"] == cls, "dom"]) | set(cl.loc[cl["cls"] == cls, "dom"]))
    VF[cls] = {}
    DELTA[cls] = {}
    for opt in [INST_ALL] + (insts if len(insts) > 1 else []):
        by_inst = opt != INST_ALL
        h_all = hl[(hl["cls"] == cls) & ((hl["dom"] == opt) if by_inst else True)]
        p_sub = P[(P["cls"] == cls) & ((P["dom"] == opt) if by_inst else True)]
        if h_all.empty and p_sub.empty:
            continue
        ha = per_unit_max(h_all, "vh", by_inst)
        ph = per_unit_max(p_sub, "vh", by_inst) if len(p_sub) else p_sub
        pc = per_unit_max(p_sub, "vc", by_inst) if len(p_sub) else p_sub
        gk = ["corner", "freq"]
        s_ha = stats_by(ha, "vh", gk)
        s_ph = stats_by(ph, "vh", gk) if len(ph) else pd.DataFrame(columns=gk + ["mean", "std", "count"])
        s_pc = stats_by(pc, "vc", gk) if len(pc) else pd.DataFrame(columns=gk + ["mean", "std", "count"])
        fks = sorted({(r.corner, r.freq) for s in (s_ha, s_ph, s_pc) for r in s.itertuples()}, key=lambda t: t[1])

        def pick(s):
            d = {(r.corner, r.freq): r for r in s.itertuples()}
            return dict(
                mean=[None if (c, f) not in d or pd.isna(d[(c, f)].mean) else round(float(d[(c, f)].mean), 4) for c, f in fks],
                std=[None if (c, f) not in d or pd.isna(d[(c, f)].std) else round(float(d[(c, f)].std), 4) for c, f in fks],
                n=[0 if (c, f) not in d else int(d[(c, f)].count) for c, f in fks])

        mdom_c = ILAS_TO_MODEL.get(cls)
        dd = None
        s_pp = pd.DataFrame(columns=gk + ["mean", "std", "count"])
        if len(ph):
            dd = ph.merge(pc, on=["uid", "cls", "corner", "freq"] + (["dom"] if by_inst else []))
            dd["dv"] = dd["vc"] - dd["vh"]
            if mdom_c in LINES:
                dd["vp"] = dd["vh"] + itd_model(dd["vh"].values, mdom_c)
                s_pp = stats_by(dd, "vp", gk)
        VF[cls][opt] = dict(freq=[f for c, f in fks], corner=[c for c, f in fks],
                            hot_all=pick(s_ha), hot_pair=pick(s_ph), cold_pair=pick(s_pc), model_pair=pick(s_pp))
        if dd is not None:
            if opt == INST_ALL and mdom_c in LINES:
                UP_LIST.append(dd[["uid", "cls", "corner", "freq", "vh", "vc"]].copy())
            fit = fit_itd(dd["vh"], dd["dv"])
            pts = dd[["vh", "dv"]].round(4)
            DELTA[cls][opt] = dict(pts=pts.values.tolist(), fit=fit)
            fr = {k: v for k, v in fit.items() if k not in ("hinge_curve", "seg1")}
            fr.update(cls=cls, option=opt, units=int(dd["uid"].nunique()))
            FIT_ROWS.append(fr)
fit_df = pd.DataFrame(FIT_ROWS)
fit_df.to_csv(REP / f"itd_empirical_fit_per_domain{FILE_TAG}.csv", index=False)
P.to_csv(REP / f"paired_points_hot_cold_per_instance{FILE_TAG}.csv", index=False)

# ---------------------------------------------------------------- sample tables
def date_range(s):
    d = pd.to_datetime(s, errors="coerce", utc=True)
    return (d.min().strftime("%Y-%m-%d") if d.notna().any() else "", d.max().strftime("%Y-%m-%d") if d.notna().any() else "")


tp = []
for (co, pg), g in hot.groupby(["COHORT", "Program"]):
    a, b = date_range(g["LOTS End"])
    tp.append(dict(Cohort=co, Class_TP=pg, Hot_sessions=len(g), Hot_units=g["VISUAL_ID"].nunique(), Lots=g["Lot"].nunique(),
                   With_ILAS_hot=int(g["has_ilas"].sum()), With_cold_CSM_session=int(g["has_cold_session"].sum()),
                   Paired_sessions=int(g["paired"].sum()), First_end=a, Last_end=b))
tp = pd.DataFrame(tp).sort_values(["Cohort", "Hot_sessions"], ascending=[True, False])
tp.to_csv(REP / f"sample_by_class_tp{FILE_TAG}.csv", index=False)
tot = dict(
    hot_sessions=len(hot), hot_units=int(hot["VISUAL_ID"].nunique()), hot_with_ilas=int(hot["has_ilas"].sum()),
    cold_sessions_matched=int(hot["has_cold_session"].sum()), paired=int(hot["paired"].sum()),
    paired_units=int(hot.loc[hot["paired"], "VISUAL_ID"].nunique()), lots=int(hot["Lot"].nunique()),
    paired_lots=int(hot.loc[hot["paired"], "Lot"].nunique()), dups=dups,
    cold_sessions_total=int(len(cold_sess)), cold_unmatched=cold_unmatched_sessions,
    cold_points=int(len(cold)), pair_points=int(len(P)), model_units=int(model_units),
)
print(tot)


def df_html(df, cls="tbl"):
    return df.to_html(index=False, classes=cls, border=0, escape=True, na_rep="")


# UPM per die
upm_info = []
for c in UPM_COLS:
    m = re.search(r"(SORT_U1\.U\d)$", c)
    die = m.group(1).replace("SORT_", "") if m else "?"
    if "FULLDIE" in c:
        upm_info.append((c, die, "FULLDIE " + re.sub(r"^UPM_\d+_(\w+?)_FULLDIE_(\d{4})_MED.*$", r"\1 @\2", c)))
cb = [c for c in UPM_COLS if "COREB" in c and "_0950_MED" in c]
hot_upm = hot[["uid", "paired"]].copy()
for c in UPM_COLS:
    hot_upm[c] = pd.to_numeric(hot[c], errors="coerce")
if cb:
    hot_upm["COREB_0950_mean"] = hot_upm[cb].mean(axis=1)
    upm_info.append(("COREB_0950_mean", "U1.U5", "COREB slices @0950 (unit mean)"))
nplot = len(upm_info)
ncol = 4
nrow = int(np.ceil(nplot / ncol))
fig_upm = make_subplots(rows=nrow, cols=ncol, subplot_titles=[f"{d}: {t}"[:48] for c, d, t in upm_info])
upm_rows = []
for i, (c, die, title) in enumerate(upm_info):
    r, k = divmod(i, ncol)
    for nm, mask, col in (("all hot units", np.ones(len(hot_upm), bool), "#888"), ("paired units", hot_upm["paired"].values, "#d62728")):
        v = hot_upm.loc[mask, c].dropna()
        fig_upm.add_trace(go.Box(y=v, name=nm, marker_color=col, showlegend=(i == 0), boxmean=True, legendgroup=nm), row=r + 1, col=k + 1)
        upm_rows.append(dict(Die=die, UPM=title, Set=nm, N=len(v), Mean=v.mean(), Std=v.std(), P5=v.quantile(.05), Median=v.median(), P95=v.quantile(.95)))
fig_upm.update_layout(height=260 * nrow + 80, margin=dict(l=40, r=20, t=50, b=30), template="plotly_white")
upm_tbl = pd.DataFrame(upm_rows).round(4)
upm_tbl.to_csv(REP / f"upm_distribution_per_die{FILE_TAG}.csv", index=False)
upm_div = fig_upm.to_html(full_html=False, include_plotlyjs=False, div_id="upm_fig")

# model table html (v2): static-across-units statement, role per line, crossover, bold outline for two-line domains
def model_html():
    hdr = ("<tr><th>Domain</th><th>Lines</th><th>Line</th><th>Role</th><th>vstart</th><th>slope</th><th>vcutoff</th>"
           "<th>tcutoff</th><th>allowNegativeItd</th><th>Crossover V</th><th>Units carrying this model</th>"
           "<th>Distinct model strings</th></tr>")
    body = []
    for d in ["IA", "AT", "GT", "CCF", "HUB", "LPATOM"]:
        g = mt[mt["domain"] == d]
        if g.empty:
            continue
        r = g.iloc[0]
        segs = r["model"].split("%")
        nl = len(segs)
        xo = XO.get(d)
        if nl == 1:
            xo_txt = "n/a (single line)"
        elif xo is None:
            xo_txt = "n/a"
        else:
            how = "vstart of line 2" if LINES[d][1]["vstart"] >= 0 else "intersection of the two lines (vstart=-1)"
            xo_txt = f"{xo:.4f} ({how})"
        units_txt = f"{int(g['units'].sum()) if len(g) == 1 else int(r['units'])} of {model_units} (100%)" if len(g) == 1 else f"{int(r['units'])} of {model_units}"
        rows_html = []
        for si, seg in enumerate(segs):
            f = seg_fields(seg)
            role = "single line, whole range" if nl == 1 else ("below crossover" if si == 0 else "above crossover")
            cells = []
            if si == 0:
                cells.append(f'<td class="rs dcell" rowspan="{nl}"><b>{d}</b></td><td class="rs" rowspan="{nl}">{nl}</td>')
            cells.append(f"<td>{si + 1}</td><td>{role}</td><td>{f['vstart']}</td><td>{f['slope']}</td><td>{f['vcutoff']}</td>"
                         f"<td>{f['tcutoff']}</td><td>{f['allowNegativeItd']}</td>")
            if si == 0:
                cells.append(f'<td class="rs" rowspan="{nl}">{xo_txt}</td><td class="rs" rowspan="{nl}">{units_txt}</td>'
                             f'<td class="rs lcell" rowspan="{nl}">{len(g)}</td>')
            rows_html.append("<tr>" + "".join(cells) + "</tr>")
        body.append(f'<tbody class="{"two" if nl > 1 else "one"}">' + "".join(rows_html) + "</tbody>")
    return '<table class="tbl mt">' + hdr + "".join(body) + "</table>"


model_tbl = model_html()
PROGS = sorted(set(M["Program"]))
STATIC_OK = bool((mt.groupby("domain").size() == 1).all())

fit_show = fit_df.copy()
for c in ("slope_all_V_per_C", "slope_low_V_per_C", "slope_high_V_per_C"):
    if c in fit_show:
        fit_show[c] = fit_show[c].round(5)

js_data = dict(VF=VF, DELTA=DELTA, MODEL=dom_model, MAP=ILAS_TO_MODEL, DT=DT, T_HOT=T_HOT, T_COLD=T_COLD)

# ================================================================ ITD model review (v2)
from scipy.optimize import linprog
import scipy.sparse as sp

UP = pd.concat(UP_LIST, ignore_index=True)
UP["mdom"] = UP["cls"].map(ILAS_TO_MODEL)
UP["lot"] = UP["uid"].map(dict(zip(hot["uid"], hot["Lot"])))
UP["dv"] = UP["vc"] - UP["vh"]
for col in ("p_none", "p_A", "p_cur", "p_lsq", "p_q95", "p_q99", "cv_lsq", "cv_q95", "cv_q99"):
    UP[col] = np.nan
for md, g in UP.groupby("mdom"):
    v = g["vh"].values
    UP.loc[g.index, "p_none"] = v + itd_model(v, md, "N")
    UP.loc[g.index, "p_A"] = v + itd_model(v, md, "A")
    UP.loc[g.index, "p_cur"] = v + itd_model(v, md, "B")


def design(v, bp):
    cols = [np.ones_like(v), v]
    if bp is not None:
        cols.append(np.maximum(v - bp, 0.0))
    return np.column_stack(cols)


def fit_lsq(v, y, bp):
    return np.linalg.lstsq(design(v, bp), y, rcond=None)[0]


def fit_q(v, y, bp, q):
    X = design(v, bp)
    n, p = X.shape
    c = np.r_[np.zeros(p), q * np.ones(n), (1 - q) * np.ones(n)]
    A = sp.hstack([sp.csr_matrix(X), sp.identity(n, format="csr"), -sp.identity(n, format="csr")], format="csr")
    res = linprog(c, A_eq=A, b_eq=y, bounds=[(None, None)] * p + [(0, None)] * (2 * n), method="highs")
    if res.status != 0:
        return None
    return res.x[:p]


def fit_variants(v, y, bp):
    out = {"lsq": fit_lsq(v, y, bp)}
    for k, q in Q_TARGETS.items():
        out[k] = fit_q(v, y, bp, q)
    return out


def predict_dv(v, b, bp, neg):
    out = design(v, bp) @ b
    return out if neg else np.maximum(out, 0.0)


def b_to_lines(b, bp):
    c0, c1 = float(b[0]), float(b[1])
    ls = [dict(slope=-c1 / DT, vcut=(-c0 / c1 if abs(c1) > 1e-12 else None))]
    if bp is not None:
        c2 = float(b[2])
        a, s = c0 - c2 * bp, c1 + c2
        ls.append(dict(slope=-s / DT, vcut=(-a / s if abs(s) > 1e-12 else None)))
    return ls


PARAMS = {}
CURVES = {}
for md, g in UP.groupby("mdom"):
    v, y = g["vh"].values, g["dv"].values
    L = LINES[md]
    neg = L[0]["neg"]
    bp = XO[md]
    note = ""
    if bp is not None:
        ident = abs(L[0]["slope"] - L[1]["slope"]) < 1e-12 and abs(L[0]["vcut"] - L[1]["vcut"]) < 1e-12
        share = float((v < bp).mean())
        if ident:
            bp, note = None, "both lines identical: refit as one line"
        elif share < 0.05 or share > 0.95:
            bp, note = None, f"crossover {XO[md]:.3f} V outside the data bulk ({share * 100:.0f}% of points below): refit as one line"
    fits = fit_variants(v, y, bp)
    for k, b in fits.items():
        if b is None:
            fits[k] = fits["lsq"]
            note += f" {k} LP failed: LSQ used."
    for k, b in fits.items():
        UP.loc[g.index, "p_" + k] = v + predict_dv(v, b, bp, neg)
    # leave-one-lot-out cross-validation
    for lot in sorted(g["lot"].unique()):
        te = (g["lot"] == lot).values
        if (~te).sum() < 50 or te.sum() == 0:
            continue
        fk = fit_variants(v[~te], y[~te], bp)
        for k, b in fk.items():
            if b is None:
                b = fk["lsq"]
            UP.loc[g.index[te], "cv_" + k] = v[te] + predict_dv(v[te], b, bp, neg)
    grid = np.linspace(np.percentile(v, 0.5), np.percentile(v, 99.5), 60)
    cur = itd_model(grid, md, "B")
    cv_ = {"current": cur, "A": itd_model(grid, md, "A")}
    for k, b in fits.items():
        cv_[k] = predict_dv(grid, b, bp, neg)
    CURVES[md] = dict(v=[round(float(x), 4) for x in grid], **{k: [round(float(x) * 1000, 2) for x in a] for k, a in cv_.items()})
    PARAMS[md] = dict(
        n=int(len(g)), units=int(g["uid"].nunique()), lots=int(g["lot"].nunique()), classes=sorted(g["cls"].unique()),
        structure="two-line" if bp is not None else "single-line", fit_crossover=bp, note=note.strip(),
        current=dict(lines=[dict(slope=l["slope"], vcut=l["vcut"], vstart=l["vstart"]) for l in L], crossover=XO[md], allow_neg=neg),
        **{k: dict(lines=b_to_lines(b, bp)) for k, b in fits.items()})


def stats(e_v):
    e = np.asarray(e_v, float) * 1000.0
    e = e[~np.isnan(e)]
    if len(e) == 0:
        return None
    return dict(n=int(len(e)), sf0=round(float((e < -SF_EPS_MV).mean() * 100), 1),
                sf10=round(float((e <= -(SF_BIG_MV - SF_EPS_MV)).mean() * 100), 1), med=round(float(np.median(e)), 1),
                p5=round(float(np.percentile(e, 5)), 1), p1=round(float(np.percentile(e, 1)), 1),
                bias=round(float(e.mean()), 1), mae=round(float(np.abs(e).mean()), 1))


VARIANT_COL = {"current": "p_cur", "lsq": "p_lsq", "q95": "p_q95", "q99": "p_q99",
               "lsq_cv": "cv_lsq", "q95_cv": "cv_q95", "q99_cv": "cv_q99"}


def status_of(s):
    if s["sf10"] > TOL_SF10:
        return "Under-protects"
    if s["sf0"] > TOL_SF0:
        return "Marginal"
    if s["med"] > OVER_MARGIN_MV:
        return "Over-guard-banded"
    return "OK"


SC, SC_ROWS, REV = {}, [], {}
for cls, g in UP.groupby("cls"):
    s = stats(g["p_cur"] - g["vc"])
    s.update(units=int(g["uid"].nunique()), mdom=ILAS_TO_MODEL[cls], conf=MAP_CONF.get(cls, "low"))
    s["status"] = status_of(s)
    cvs = stats(g["cv_lsq"] - g["vc"])
    s["mae_cv_lsq"] = cvs["mae"] if cvs else None
    s["gain"] = round(s["mae"] - cvs["mae"], 1) if cvs else None
    c95 = stats(g["cv_q95"] - g["vc"])
    s["sf10_cv_q95"] = c95["sf10"] if c95 else None
    SC[cls] = s
    fr = []
    for (corner, freq), h in sorted(g.groupby(["corner", "freq"]), key=lambda t: t[0][1]):
        fs = stats(h["p_cur"] - h["vc"])
        fs.update(corner=corner, freq=float(freq), hot=round(float(h["vh"].mean()), 4), cold=round(float(h["vc"].mean()), 4),
                  pred=round(float(h["p_cur"].mean()), 4))
        fr.append(fs)
        SC_ROWS.append(dict(cls=cls, mdom=ILAS_TO_MODEL[cls], **fs))
    REV[cls] = dict(mdom=ILAS_TO_MODEL[cls], conf=MAP_CONF.get(cls, "low"), sc=s, freq=fr,
                    pts=g[["vh", "vc", "p_cur"]].round(4).values.tolist())

rank_key = {"Under-protects": (0, lambda s: -s["sf10"]), "Marginal": (1, lambda s: -s["sf0"]),
            "Over-guard-banded": (2, lambda s: -s["med"]), "OK": (3, lambda s: abs(s["bias"]))}
PRIORITY = sorted(SC, key=lambda c: (rank_key[SC[c]["status"]][0], rank_key[SC[c]["status"]][1](SC[c])))
for i, c in enumerate(PRIORITY):
    SC[c]["rank"] = i + 1

WHATIF = {"domain": {}, "cls": {}}
for md, g in UP.groupby("mdom"):
    WHATIF["domain"][md] = {k: stats(g[c] - g["vc"]) for k, c in VARIANT_COL.items()}
for cls, g in UP.groupby("cls"):
    WHATIF["cls"][cls] = {k: stats(g[c] - g["vc"]) for k, c in VARIANT_COL.items()}
FORMULA = {}
for md, g in UP.groupby("mdom"):
    FORMULA[md] = {"none": stats(g["p_none"] - g["vc"]), "B": stats(g["p_cur"] - g["vc"]), "A": stats(g["p_A"] - g["vc"])}

# CSV outputs
pd.DataFrame(SC_ROWS).to_csv(REP / f"itd_review_scorecard_by_freq{FILE_TAG}.csv", index=False)
pd.DataFrame([dict(cls=c, **{k: v for k, v in SC[c].items()}) for c in PRIORITY]).to_csv(
    REP / f"itd_review_scorecard_by_domain{FILE_TAG}.csv", index=False)
prm_rows = []
for md, p in PARAMS.items():
    for var in ("current", "lsq", "q95", "q99"):
        for li, l in enumerate(p[var]["lines"]):
            prm_rows.append(dict(model_domain=md, variant=var, line=li + 1, slope=l["slope"], vcutoff=l["vcut"],
                                 crossover=p["current"]["crossover"] if var == "current" else p["fit_crossover"],
                                 structure=p["structure"], n=p["n"], units=p["units"], lots=p["lots"], note=p["note"]))
pd.DataFrame(prm_rows).to_csv(REP / f"itd_refit_per_model_domain{FILE_TAG}.csv", index=False)
UP.round(5).to_csv(REP / f"predicted_cold_points_unit_level{FILE_TAG}.csv", index=False)
print("review: classes", len(SC), "points", len(UP))
for c in PRIORITY:
    s = SC[c]
    print(f"{s['rank']:>2} {c:6} {s['mdom']:6} n={s['n']:>5} sf0={s['sf0']:>5} sf10={s['sf10']:>5} med={s['med']:>6} bias={s['bias']:>6} mae={s['mae']:>5} {s['status']}")

REVIEW = dict(REV=REV, PRIORITY=PRIORITY, WHATIF=WHATIF, PARAMS=PARAMS, CURVES=CURVES, FORMULA=FORMULA,
              CONST=dict(TOL_SF10=TOL_SF10, TOL_SF0=TOL_SF0, OVER_MARGIN_MV=OVER_MARGIN_MV, SF_BIG_MV=SF_BIG_MV,
                         SF_EPS_MV=SF_EPS_MV, Q=Q_TARGETS, DT=DT), MODEL_MAP=MODEL_MAP, MAP_CONF=MAP_CONF)


def clean(o):
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [clean(v) for v in o]
    if isinstance(o, float) and (np.isnan(o) or np.isinf(o)):
        return None
    return o


DATA_JSON = json.dumps(clean(js_data), separators=(",", ":"))
REVIEW_JSON = json.dumps(clean(REVIEW), separators=(",", ":"))
(REP / f"vf_report_data{FILE_TAG}.json").write_text(DATA_JSON)
(REP / f"itd_review_data{FILE_TAG}.json").write_text(REVIEW_JSON)

# ---------------------------------------------------------------- HTML
tpl = (RUN / "report_template_v2.html").read_text(encoding="utf-8")
html = (tpl.replace("%%PLOTLYJS%%", get_plotlyjs())
        .replace("%%DATA%%", DATA_JSON)
        .replace("%%REVIEW%%", REVIEW_JSON)
        .replace("%%TOT%%", json.dumps(tot))
        .replace("%%TP_TABLE%%", df_html(tp))
        .replace("%%MODEL_TABLE%%", model_tbl)
        .replace("%%MODEL_STATIC%%", ("All " + str(model_units) + " Classhot sessions in all " + str(len(PROGS)) + " Class TPs carry exactly one "
                                      "model string per domain (" + ("verified" if STATIC_OK else "NOT verified - several strings found") +
                                      "): the cutoff, slope and tcutoff values are static, not per unit or per die."))
        .replace("%%UPM_DIV%%", upm_div)
        .replace("%%UPM_TABLE%%", df_html(upm_tbl))
        .replace("%%FIT_TABLE%%", df_html(fit_show[fit_show["option"] == INST_ALL].drop(columns=["option"], errors="ignore")) if len(fit_show) else "")
        .replace("%%STAMP%%", STAMP))
out = REP / f"ITM_hot_vs_cold_VF_{STAMP}{FILE_TAG}.html"
out.write_text(html, encoding="utf-8")
print("wrote", out, out.stat().st_size)
