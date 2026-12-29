"""Classhot vs Classcold VF comparison + ITD model summary (25M0 + 25M1).
Run after build_cold_vf.py. Output: report\\ITM_hot_vs_cold_VF_<date>.html and CSVs.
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

# Assumed (inference, not sourced) mapping model domain -> ILAS domain classes
MODEL_MAP = {
    "IA": ["CR", "CRFCT"],
    "AT": ["AT"],
    "GT": ["GT", "GTVPG"],
    "CCF": ["CCF"],
    "LPATOM": ["SAAT"],
    "HUB": [],
}
ILAS_TO_MODEL = {c: m for m, cs in MODEL_MAP.items() for c in cs}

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
mt.to_csv(REP / "itd_model_per_domain.csv", index=False)
# dominant model per domain
dom_model = {}
for d, g in mt.groupby("domain"):
    top = g.sort_values("units", ascending=False).iloc[0]
    dom_model[d] = dict(model=top["model"], segs=[seg_fields(s) for s in top["model"].split("%")],
                        n_variants=int(len(g)), units=int(top["units"]), total_units=int(g["units"].sum()))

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

        VF[cls][opt] = dict(freq=[f for c, f in fks], corner=[c for c, f in fks],
                            hot_all=pick(s_ha), hot_pair=pick(s_ph), cold_pair=pick(s_pc))
        if len(ph):
            dd = ph.merge(pc, on=["uid", "cls", "corner", "freq"] + (["dom"] if by_inst else []))
            dd["dv"] = dd["vc"] - dd["vh"]
            fit = fit_itd(dd["vh"], dd["dv"])
            pts = dd[["vh", "dv"]].round(4)
            DELTA[cls][opt] = dict(pts=pts.values.tolist(), fit=fit)
            fr = {k: v for k, v in fit.items() if k not in ("hinge_curve", "seg1")}
            fr.update(cls=cls, option=opt, units=int(dd["uid"].nunique()))
            FIT_ROWS.append(fr)
fit_df = pd.DataFrame(FIT_ROWS)
fit_df.to_csv(REP / "itd_empirical_fit_per_domain.csv", index=False)
P.to_csv(REP / "paired_points_hot_cold_per_instance.csv", index=False)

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
tp.to_csv(REP / "sample_by_class_tp.csv", index=False)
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
upm_tbl.to_csv(REP / "upm_distribution_per_die.csv", index=False)
upm_div = fig_upm.to_html(full_html=False, include_plotlyjs=False, div_id="upm_fig")

# model table html
def model_html():
    out = []
    for d in ["IA", "AT", "HUB", "GT", "CCF", "LPATOM"]:
        g = mt[mt["domain"] == d]
        if g.empty:
            continue
        for r in g.itertuples():
            for si, seg in enumerate(r.model.split("%")):
                f = seg_fields(seg)
                out.append(dict(Domain=d, Variant=f"#{g.index.get_loc(r.Index) + 1}", Units=r.units, Paired=r.paired_units,
                                Line=si + 1, vstart=f["vstart"], slope=f["slope"], vcutoff=f["vcutoff"], tcutoff=f["tcutoff"],
                                allowNegativeItd=f["allowNegativeItd"], Programs=r.programs if si == 0 else ""))
    return pd.DataFrame(out)


model_tbl = model_html()

fit_show = fit_df.copy()
for c in ("slope_all_V_per_C", "slope_low_V_per_C", "slope_high_V_per_C"):
    if c in fit_show:
        fit_show[c] = fit_show[c].round(5)

js_data = dict(VF=VF, DELTA=DELTA, MODEL=dom_model, MAP=ILAS_TO_MODEL, DT=DT, T_HOT=T_HOT, T_COLD=T_COLD)


def clean(o):
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [clean(v) for v in o]
    if isinstance(o, float) and (np.isnan(o) or np.isinf(o)):
        return None
    return o


DATA_JSON = json.dumps(clean(js_data), separators=(",", ":"))
(REP / "vf_report_data.json").write_text(DATA_JSON)

# ---------------------------------------------------------------- HTML
tpl = (RUN / "report_template.html").read_text(encoding="utf-8")
html = (tpl.replace("%%PLOTLYJS%%", get_plotlyjs())
        .replace("%%DATA%%", DATA_JSON)
        .replace("%%TOT%%", json.dumps(tot))
        .replace("%%TP_TABLE%%", df_html(tp))
        .replace("%%MODEL_TABLE%%", df_html(model_tbl))
        .replace("%%UPM_DIV%%", upm_div)
        .replace("%%UPM_TABLE%%", df_html(upm_tbl))
        .replace("%%FIT_TABLE%%", df_html(fit_show[fit_show["option"] == INST_ALL].drop(columns=["option"], errors="ignore")) if len(fit_show) else "")
        .replace("%%STAMP%%", STAMP))
out = REP / f"ITM_hot_vs_cold_VF_{STAMP}.html"
out.write_text(html, encoding="utf-8")
print("wrote", out, out.stat().st_size)
