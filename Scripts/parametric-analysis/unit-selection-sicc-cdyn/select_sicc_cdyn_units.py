"""Pick 5 extra PVT units that span the SICC / CDYN range (high / typical / low) across all domains.

Separate from build_tail_unit_selection.py (which is not modified or imported-from at runtime).
  * Candidates : units of the selection CSV (Group = "To choose from") that are NOT in the already-suggested tail list
                 (the Passed / Failed reference units are excluded as well).
  * Population : By-Class-TP-final NVLAX62A0H25H00S6.csv + NVLAX62A0H25G0.csv (the only files that carry CDYN).
  * Metrics    : SICC V1 (raw) per domain  - Atom, SA-Atom, Core, GT, NPU, SAQ
                 CDYN V1 per domain        - Atom (AT00..03), Core (IA00..03), GT (GT_ICC_CALCPP_CDYN_GT, U4),
                                             SA unit (GT_ICC_CALCPP_ARW CDYN, U2: shared by SA-Atom / NPU / SAQ)
  * Level      : robust z = (x - population median) / (1.4826 * MAD)
Output folder: R:\\Products\\NVL\\NVL-AX\\Analysis\\Unit selection PVT SICC CDYN\\
"""
from __future__ import annotations

import argparse
import itertools
import re
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

WEEKLY = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull")
ANALYSIS = Path(r"R:\Products\NVL\NVL-AX\Analysis")
SEL_CSV = ANALYSIS / "Unit selection PVT" / "2026_46_units for selection raw data.csv"
SUGGESTED_CSV = ANALYSIS / "Unit selection PVT" / "2026_46_tail_unit_selection_suggested.csv"
POP_CSVS = [WEEKLY / "By-Class-TP-final" / "NVLAX62A0H25H00S6.csv", WEEKLY / "By-Class-TP-final" / "NVLAX62A0H25G0.csv"]
OUT_DIR = ANALYSIS / "Unit selection PVT SICC CDYN"

VID_C, LOT_C, PROG_C = ["VISUAL_ID", "Visual ID"], ["Lot_CLASSHOT", "LOTFROMFS", "Lot"], ["Program Name_CLASSHOT", "Program Name"]

# SICC: domain -> token regex (same mapping as the tail-unit report)
SICC_DOMAINS = {"Atom": r"AT\d+", "SA-Atom": r"SAAT", "Core": r"IA\d+", "GT": r"GT", "NPU": r"SANPU", "SAQ": r"SA"}
# CDYN: domain -> token regex of PP_CDYN (power unit 5) columns
CDYN_PP = {"Atom": r"AT\d+", "Core": r"IA\d+"}
SICC_RX = re.compile(r"PP_SICC_?(?:U1)?PU(?P<pu>\d+)_CLASSHOT_(?P<tok>[A-Za-z0-9]+)-V1_Value$")
CDYN_RX = re.compile(r"PP_CDYN_?(?:U1)?PU(?P<pu>\d+)_CLASSHOT_(?P<tok>[A-Za-z0-9]+)-V1_Value$")
GT_CDYN_RX = re.compile(r"GT_ICC_CALCPP_CDYN_GT_V1_SORT_(?:U1\.)?U4$")
SA_CDYN_RX = re.compile(r"GT_ICC_CALCPP_ARW_V1_CDYN_SORT_(?:U1\.)?U2$")

METRICS = [f"SICC|{d}" for d in SICC_DOMAINS] + ["CDYN|Atom", "CDYN|Core", "CDYN|GT", "CDYN|SA unit (U2)"]
# UPM per power unit (same normalisation as build_tail_unit_selection.py). Used only as a completeness check, not for scoring.
UPM_COLS = {
    "UPM|U5": (r"UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_0950_MED_SORT_(?:U1\.)?U5", 9154.0),
    "UPM|U2": (r"TPI_UPM::UPM_X_SCREEN_K_START_X_X_X_X_FEM_CALC_UPM_FEM_LVT_ATOMALL_PDK0P9_0950MV_SORT_(?:U1\.)?U2", None),
    "UPM|U4": (r"UPM_2007_DPMH130P48ULVTINVD4_FULLDIE_0950_MED_SORT_(?:U1\.)?U4", 7694.0),
}
UPM_KEYS = list(UPM_COLS)
ALL_KEYS = METRICS + UPM_KEYS


def first(cands, hs):
    return next((c for c in cands if c in hs), None)


def rowmax(df, cols):
    if not cols:
        return np.full(len(df), np.nan)
    a = df[cols].apply(pd.to_numeric, errors="coerce").to_numpy(float)
    a = np.where(np.isfinite(a) & (a > 0), a, np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return np.nanmax(a, axis=1)


def load_metrics(path: Path) -> pd.DataFrame:
    hdr = pd.read_csv(path, nrows=0).columns.tolist()
    hs = set(hdr)
    vid, lot, prog = first(VID_C, hs), first(LOT_C, hs), first(PROG_C, hs)
    cols = {m: [] for m in METRICS}
    for c in hdr:
        m = SICC_RX.search(c)
        if m:
            for d, rx in SICC_DOMAINS.items():
                if re.fullmatch(rx, m["tok"]):
                    cols[f"SICC|{d}"].append(c)
        m = CDYN_RX.search(c)
        if m:
            for d, rx in CDYN_PP.items():
                if re.fullmatch(rx, m["tok"]):
                    cols[f"CDYN|{d}"].append(c)
        if GT_CDYN_RX.search(c):
            cols["CDYN|GT"].append(c)
        if SA_CDYN_RX.search(c):
            cols["CDYN|SA unit (U2)"].append(c)
    upm_src = {}
    for k, (pat, div) in UPM_COLS.items():
        c = next((h for h in hdr if re.fullmatch(pat, h)), None)
        if c:
            upm_src[k] = (c, div)
    use = {x for x in (vid, lot, prog) if x} | {c for v in cols.values() for c in v} | {c for c, _ in upm_src.values()}
    df = pd.read_csv(path, usecols=sorted(use), low_memory=False)
    out = {"VID": df[vid].astype(str).str.strip().to_numpy(),
           "Lot": df[lot].fillna("").astype(str).str.strip().to_numpy() if lot else np.full(len(df), ""),
           "Prog": df[prog].fillna("").astype(str).str.strip().to_numpy() if prog else np.full(len(df), "")}
    for m in METRICS:
        out[m] = rowmax(df, cols[m])
    for k in UPM_KEYS:
        if k in upm_src:
            c, div = upm_src[k]
            x = pd.to_numeric(df[c], errors="coerce").to_numpy(float)
            out[k] = x / div if div else x
        else:
            out[k] = np.full(len(df), np.nan)
    res = pd.DataFrame(out)
    print(f"  {path.name}: {len(res)} rows; columns per metric: " + ", ".join(f"{m.split('|')[0]}-{m.split('|')[1]}={len(cols[m])}" for m in METRICS))
    return res


def robust_stats(v):
    v = v[np.isfinite(v)]
    med = float(np.median(v))
    mad = 1.4826 * float(np.median(np.abs(v - med)))
    return dict(n=len(v), median=med, sigma=mad if mad > 0 else float(np.std(v)), p1=float(np.percentile(v, 1)),
                p5=float(np.percentile(v, 5)), p95=float(np.percentile(v, 95)), p99=float(np.percentile(v, 99)), sorted=np.sort(v))


def load_all():
    print("Loading population / selection ...")
    pop = pd.concat([load_metrics(p) for p in POP_CSVS], ignore_index=True).drop_duplicates(["VID", "Lot"], keep="last")
    sel_raw = pd.read_csv(SEL_CSV, usecols=lambda c: c in set(VID_C) | {"Group"}, low_memory=False)
    vidc = first(VID_C, set(sel_raw.columns))
    sel = load_metrics(SEL_CSV)
    grp = sel_raw[[vidc, "Group"]].copy()
    grp[vidc] = grp[vidc].astype(str).str.strip()
    # a unit can appear in several rows (e.g. several lots / runs): one row per VID = mean of its valid rows
    num = sel.groupby("VID", sort=False)[ALL_KEYS].mean()
    meta = sel.groupby("VID", sort=False)[["Lot", "Prog"]].agg(lambda s: "; ".join(sorted({x for x in s if x})))
    nrun = sel.groupby("VID", sort=False).size().rename("Runs")
    g = grp.drop_duplicates(vidc).set_index(vidc)["Group"]
    units = num.join(meta).join(nrun).join(g.rename("Group"))
    units.index.name = "VID"
    sug = pd.read_csv(SUGGESTED_CSV)
    sug_vids = set(sug[first(["Visual ID", "VISUAL_ID", "VID"], set(sug.columns))].astype(str).str.strip())
    pop = pop[~pop["VID"].isin(set(units.index))]
    print(f"  population units: {len(pop)} | selection units: {len(units)} | already suggested: {len(sug_vids)}")
    return pop, units, sug_vids


N_PICK = 5
HI_T, LO_T = 2.0, -2.0      # target robust z for "high" / "low" (clipped to what the candidate pool can offer)
LEVEL_SIGMA, TYP_SIGMA = 1.0, 0.5  # label: z >= +1 HIGH, z <= -1 LOW, |z| <= 0.5 TYPICAL
LEVEL_CSS = {"HIGH": "#f4b6b6", "LOW": "#b6cdf4", "TYP": "#c4e8c0", "": "#ffffff"}


def level(z):
    if not np.isfinite(z):
        return ""
    return "HIGH" if z >= LEVEL_SIGMA else "LOW" if z <= -LEVEL_SIGMA else "TYP" if abs(z) <= TYP_SIGMA else ""


def pick_units(z: pd.DataFrame):
    """Exhaustive search over all N_PICK-subsets: for every metric the subset should contain one unit near the high
    target, one near the median and one near the low target; cost = sum of the three distances over all metrics."""
    n = len(z)
    Z = z.to_numpy(float)
    combos = np.array(list(itertools.combinations(range(n), N_PICK)))
    cost = np.zeros(len(combos))
    targets = {}
    for j, m in enumerate(z.columns):
        hi, lo = min(HI_T, Z[:, j].max()), max(LO_T, Z[:, j].min())
        targets[m] = (lo, 0.0, hi)
        for t in (lo, 0.0, hi):
            cost += np.abs(Z[:, j][combos] - t).min(axis=1)
    best = combos[int(np.argmin(cost))]
    return list(z.index[best]), float(cost.min()), targets


def fmt(v, m):
    return f"{v:.4g}" if np.isfinite(v) else "n/a"


def build_html(pop, units, picks, stats, z, targets, cost, n_cand, omitted, user_mode=False):
    import plotly.graph_objects as go
    from plotly.offline import get_plotlyjs
    from plotly.subplots import make_subplots

    head = "".join(f"<th>{m.replace('|', ' ')}</th>" for m in METRICS) + "".join(f"<th>{k.replace('|', ' ')} (info)</th>" for k in UPM_KEYS)
    rows = ["<tr class='st'><td colspan='3'>Population median</td>" + "".join(f"<td>{fmt(stats[m]['median'], m)}</td>" for m in METRICS) + "<td colspan='3'></td></tr>",
            "<tr class='st'><td colspan='3'>Population sigma (robust)</td>" + "".join(f"<td>{fmt(stats[m]['sigma'], m)}</td>" for m in METRICS) + "<td colspan='3'></td></tr>",
            "<tr class='st'><td colspan='3'>Population P1 / P99</td>" + "".join(f"<td>{fmt(stats[m]['p1'], m)} / {fmt(stats[m]['p99'], m)}</td>" for m in METRICS) + "<td colspan='3'></td></tr>"]
    for v in picks:
        r = units.loc[v]
        cells = ""
        for m in METRICS:
            lv = level(z.loc[v, m])
            cells += f"<td style='background:{LEVEL_CSS[lv]}'>{fmt(r[m], m)}<br><small>z={z.loc[v, m]:+.2f} {lv}</small></td>"
        cells += "".join(f"<td>{fmt(r[k], k)}</td>" for k in UPM_KEYS)
        rows.append(f"<tr><td><b>{v}</b></td><td>{r['Lot']}</td><td>{r['Prog']}</td>{cells}</tr>")
    cover = "".join(
        f"<tr><td>{m.replace('|', ' ')}</td>" + "".join(
            f"<td>{', '.join(f'{v} ({z.loc[v, m]:+.2f})' for v in picks if level(z.loc[v, m]) == lv) or '-'}</td>" for lv in ("HIGH", "TYP", "LOW")) + "</tr>"
        for m in METRICS)

    fig = make_subplots(rows=2, cols=5, subplot_titles=[m.replace("|", " ") for m in METRICS], horizontal_spacing=0.05, vertical_spacing=0.14)
    rng = np.random.default_rng(1)
    colors = ["#d62728", "#1f77b4", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2", "#17becf", "#bcbd22", "#000000", "#7f3c8d", "#11a579"]
    for j, m in enumerate(METRICS):
        r_, c_ = j // 5 + 1, j % 5 + 1
        y = pop[m].to_numpy(float)
        ok = np.isfinite(y)
        fig.add_trace(go.Scattergl(x=rng.uniform(-1, 1, ok.sum()), y=y[ok], mode="markers", marker=dict(size=3, color="rgba(140,140,140,0.35)"),
                                   name="Population", legendgroup="pop", showlegend=(j == 0), hoverinfo="skip"), row=r_, col=c_)
        for k, v in enumerate(picks):
            fig.add_trace(go.Scatter(x=[-0.8 + 1.6 * k / (len(picks) - 1)], y=[units.loc[v, m]], mode="markers",
                                     marker=dict(size=13, color=colors[k], line=dict(color="black", width=1)), name=v, legendgroup=v, showlegend=(j == 0),
                                     hovertemplate=f"Visual ID: {v}<br>{m.replace('|', ' ')}: %{{y:.4g}}<br>z={z.loc[v, m]:+.2f}<extra></extra>"), row=r_, col=c_)
        s = stats[m]
        for yy, dash in ((s["median"], "solid"), (s["median"] + s["sigma"], "dot"), (s["median"] - s["sigma"], "dot"),
                         (s["median"] + 2 * s["sigma"], "dash"), (s["median"] - 2 * s["sigma"], "dash")):
            fig.add_hline(y=yy, line=dict(color="black", width=1, dash=dash), row=r_, col=c_)
        fig.update_xaxes(visible=False, range=[-1.2, 1.2], row=r_, col=c_)
    fig.update_layout(height=760, margin=dict(l=40, r=10, t=40, b=20), template="plotly_white", legend=dict(orientation="h", y=-0.04))
    div = fig.to_html(full_html=False, include_plotlyjs=False)
    omit_html = "".join(f"<li>{v}: missing {', '.join(miss)}</li>" for v, miss in omitted) or "<li>none</li>"
    if user_mode:
        title = f"NVLAX - {len(picks)} requested units: SICC / CDYN versus the general population"
        intro = (f"The {len(picks)} units were supplied by the user (not algorithmically selected). A unit with several runs shows the mean of its valid rows. "
                 "Level = robust z versus the general population (median, 1.4826*MAD; the requested units are excluded from the population): "
                 "HIGH z &ge; +1, LOW z &le; -1, TYPICAL |z| &le; 0.5. n/a = token not available for the unit.")
        omit_title = "Units with missing tokens"
    else:
        title = f"NVLAX - {len(picks)} additional units spanning the SICC / CDYN range (all domains)"
        intro = (f"Candidates: units of the selection list (Group = To choose from) that are not in the suggested tail list, and that have <b>every</b> SICC, CDYN and UPM token "
                 f"(units missing any of them are omitted): {n_cand} candidates. Level = robust z versus the general population (median, 1.4826*MAD): "
                 f"HIGH z &ge; +1, LOW z &le; -1, TYPICAL |z| &le; 0.5. The {len(picks)} units minimise the distance to a high (up to +2 sigma), a typical (median) and a low (down to -2 sigma) unit for each of the 10 metrics.")
        omit_title = "Omitted candidates (missing token)"
    html = f"""<!doctype html><html><head><meta charset='utf-8'><title>NVLAX SICC / CDYN range units</title>
<style>body{{font-family:Segoe UI,Arial;margin:18px}}table{{border-collapse:collapse;font-size:12px}}td,th{{border:1px solid #bbb;padding:3px 6px;text-align:center}}
th{{background:#eee}}tr.st td{{background:#f6f6f6;font-style:italic}}small{{color:#444}}</style></head><body>
<script>{get_plotlyjs()}</script>
<h2>{title}</h2>
<p>{intro}
Population = By-Class-TP-final NVLAX62A0H25H00S6 + NVLAX62A0H25G0. SICC = V1 raw, worst instance. CDYN: Atom/Core = worst PP_CDYN V1 instance, GT = GT_ICC_CALCPP_CDYN_GT V1 (U4), SA unit = GT_ICC_CALCPP_ARW V1 CDYN (U2, shared by SA-Atom / NPU / SAQ).</p>
<table><tr><th>Visual ID</th><th>Lot</th><th>Program</th>{head}</tr>{''.join(rows)}</table>
<h3>Coverage per metric</h3><table><tr><th>Metric</th><th>HIGH</th><th>TYPICAL</th><th>LOW</th></tr>{cover}</table>
{div}
<h3>{omit_title}</h3><ul>{omit_html}</ul></body></html>"""
    return html


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--units", nargs="+", help="Visual IDs supplied by the user; skips the algorithmic pick and reports these units versus the population")
    args = ap.parse_args()
    pop, units, sug = load_all()
    if args.units:
        ids = list(dict.fromkeys(u.strip() for u in args.units))
        rows = pop[pop["VID"].isin(ids)]
        found = set(rows["VID"])
        for v in ids:
            if v not in found:
                print(f"  NOT FOUND in population files: {v}")
        ids = [v for v in ids if v in found]
        g = rows.groupby("VID", sort=False)
        units = g[ALL_KEYS].mean().join(g[["Lot", "Prog"]].agg(lambda s: "; ".join(sorted({x for x in s if x})))).join(g.size().rename("Runs"))
        units["Group"] = "user supplied"
        pop = pop[~pop["VID"].isin(ids)]
        stats = {m: robust_stats(pop[m].to_numpy(float)) for m in METRICS}
        z_all = pd.DataFrame({m: (units[m] - stats[m]["median"]) / stats[m]["sigma"] for m in METRICS})
        miss = units.loc[ids, ALL_KEYS].isna()
        omitted = [(v, [k.replace("|", " ") for k in ALL_KEYS if miss.loc[v, k]]) for v in ids if miss.loc[v].any()]
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        out = units.loc[ids, ["Group", "Lot", "Prog", "Runs"] + ALL_KEYS].copy()
        for m in METRICS:
            out[m + "|z"] = z_all.loc[ids, m]
            out[m + "|level"] = [level(x) for x in z_all.loc[ids, m]]
        out.to_csv(OUT_DIR / "sicc_cdyn_requested_units.csv")
        pd.DataFrame({m: {k: v for k, v in s.items() if k != "sorted"} for m, s in stats.items()}).T.to_csv(OUT_DIR / "sicc_cdyn_population_stats.csv")
        html_path = OUT_DIR / "sicc_cdyn_requested_units.html"
        html_path.write_text(build_html(pop, units, ids, stats, z_all, None, 0.0, len(ids), omitted, user_mode=True), encoding="utf-8")
        print(f"units: {len(ids)} | population (excl. these): {len(pop)} | missing tokens: {omitted}")
        print(f"HTML: {html_path}")
        raise SystemExit(0)
    stats = {m: robust_stats(pop[m].to_numpy(float)) for m in METRICS}
    pool = units[(units["Group"] == "To choose from") & (~units.index.isin(sug))]
    miss = pool[ALL_KEYS].isna()
    omitted = [(v, [k.replace("|", " ") for k in ALL_KEYS if miss.loc[v, k]]) for v in pool.index if miss.loc[v].any()]
    cand = pool[~miss.any(axis=1)]
    print(f"candidates: {len(pool)} -> {len(cand)} after omitting units missing a SICC/CDYN/UPM token")
    for v, mm in omitted:
        print(f"  omitted {v}: missing {', '.join(mm)}")
    z_all = pd.DataFrame({m: (units[m] - stats[m]["median"]) / stats[m]["sigma"] for m in METRICS})
    z = z_all.loc[cand.index]
    picks, cost, targets = pick_units(z)
    print("picked:", picks, f"cost={cost:.2f}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = units.loc[picks, ["Group", "Lot", "Prog", "Runs"] + ALL_KEYS].copy()
    for m in METRICS:
        out[m + "|z"] = z_all.loc[picks, m]
        out[m + "|level"] = [level(x) for x in z_all.loc[picks, m]]
    out.to_csv(OUT_DIR / "sicc_cdyn_range_5_units.csv")
    cand[ALL_KEYS].join(z.add_suffix("|z")).to_csv(OUT_DIR / "sicc_cdyn_candidate_pool.csv")
    pd.DataFrame({m: {k: v for k, v in s.items() if k != "sorted"} for m, s in stats.items()}).T.to_csv(OUT_DIR / "sicc_cdyn_population_stats.csv")
    html_path = OUT_DIR / "sicc_cdyn_range_5_units.html"
    html_path.write_text(build_html(pop, units, picks, stats, z_all, targets, cost, len(cand), omitted), encoding="utf-8")
    print(f"\n{'unit':16s}" + "".join(f"{m.split('|')[0][:2]}-{m.split('|')[1][:6]:>9s}" for m in METRICS))
    for v in picks:
        print(f"{v:16s}" + "".join(f"{z_all.loc[v, m]:+6.2f}{level(z_all.loc[v, m])[:1] or ' ':>3s} " for m in METRICS))
    print("HTML:", html_path)
