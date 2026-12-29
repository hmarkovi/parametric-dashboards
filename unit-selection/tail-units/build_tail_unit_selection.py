"""Tail-unit selection report for the NVLAX PVT / DOE inspection list.

Compares the units of the selection CSV (Group = To choose from / Passed / Failed) with the general
population of the By-Class-TP-final CSVs, per domain (Atom, SA-Atom, Core, GT, NPU, SAQ):
  * SICC V1 (raw)                      PP_SICC_<pu>_CLASSHOT_<token>-V1_Value
  * Vmin at the highest measured freq  UPSVFPASSFLOW_<pu>_CLASSHOT_<domain>_<GHz>_<core>
  * Max DTS temperature at that freq   ILAS_<domain><n>_F#_Flow#_Freq<GHz>_C#_MaxDTS_C
Each parameter is plotted against the UPM of the domain's power unit.  Per-unit value of a multi-instance
domain (Core / Atom) = worst (max) instance.  Every point carries its Visual ID in the hover label.
Output: one self-contained HTML (+ CSVs) next to the selection CSV.
"""
# IMPLEMENTATION-TAG: TAIL-STORE-CONSUMER; STATUS: DONE-UNVALIDATED; SNAPSHOT: store-flow-20261223
from __future__ import annotations

import argparse
import re
import warnings
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs
from plotly.subplots import make_subplots

WEEKLY = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull")
SEL_CSV = Path(r"R:\Products\NVL\NVL-AX\Analysis\Unit selection PVT\2026_46_units for selection raw data.csv")
POP_CSVS = [WEEKLY / "By-Class-TP-final" / "NVLAX62A0H25H00S6.csv", WEEKLY / "By-Class-TP-final" / "NVLAX62A0H25G0.csv"]
ALL_DIR = WEEKLY / "By-Class-TP-final_ALL"
STORE_DIR = WEEKLY / "Parquet_store_full"
POP_PROGRAM_RX = re.compile(r"25(?:H|G)00")  # rows of the ALL file that belong to the population TPs

VID_C, LOT_C, PROG_C = ["VISUAL_ID", "Visual ID"], ["Lot_CLASSHOT", "LOTFROMFS", "Lot"], ["Program Name_CLASSHOT", "Program Name"]

# power unit -> (UPM column, divisor); same normalisation as build_parametric_tabs.py
UPM = {
    "U1PU5": ("UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U5", 9154.0),
    "U1PU2": ("TPI_UPM::UPM_X_SCREEN_K_START_X_X_X_X_FEM_CALC_UPM_FEM_LVT_ATOMALL_PDK0P9_0950MV_SORT_U1.U2", None),
    "U1PU4": ("UPM_2007_DPMH130P48ULVTINVD4_FULLDIE_0950_MED_SORT_U1.U4", 7694.0),
}
# name, power unit, SICC token regex, Vmin domain token, DTS domain regex
DOMAINS = [
    dict(name="Atom", pu="U1PU5", sicc=r"AT\d+", vmin="AT", dts=r"AT\d+"),
    dict(name="SA-Atom", pu="U1PU2", sicc=r"SAAT", vmin="SAAT", dts=r"SAAT\d*"),
    dict(name="Core", pu="U1PU5", sicc=r"IA\d+", vmin="CR", dts=r"CR\d+"),
    dict(name="GT", pu="U1PU4", sicc=r"GT", vmin="GT", dts=r"GT\d+"),
    dict(name="NPU", pu="U1PU2", sicc=r"SANPU", vmin="SAVPU", dts=r"SAVPU\d*"),  # NPU = VPU: Vmin / DTS tokens are SAVPU
    dict(name="SAQ", pu="U1PU2", sicc=r"SA", vmin="SAQ", dts=r"SAQ\d*"),
]
SICC_NOTE = {"SAQ": "no SAQ-specific SICC token exists; SA total (SA-V1) is used", "NPU": "SICC = SANPU token; Vmin / DTS = SAVPU tokens (VPU = NPU)",
             "Core": "worst of IA00..IA03", "Atom": "worst of AT00..AT03"}
SICC_RX = re.compile(r"PP_SICC_(?P<pu>U1PU\d+)_CLASSHOT_(?P<tok>[A-Za-z0-9]+)-V1_Value$")
VMIN_RX = re.compile(r"UPSVFPASSFLOW_(?P<pu>U1PU\d+)_CLASSHOT_(?P<tok>[A-Za-z0-9]+)_(?P<f>\d+\.\d+)_(?P<core>\d+)$")
DTS_RX = re.compile(r"^ILAS_(?P<dom>.+?)_(?P<corner>FMIN|F\d+)(?:_Flow(?P<flow>[^_]+))?_Freq(?P<f>[0-9]+(?:\.[0-9]+)?)_C(?P<ci>\d+)_MaxDTS_C$")
VMIN_VALID = (0.2, 1.8)
KINDS = {"sicc": "SICC V1 (raw)", "vmin": "Vmin", "dts": "Max DTS (C)"}
TAIL_P = 90.0
MIN_SCORE_COVERAGE = 0.30  # a metric is scored only if >= 30 % of the population rows have a value (sparse DTS tokens are plotted, not scored)
DTS_SIGMA_FLOOR = 2.0      # DTS is quantised to ~1 C; keep z-scores meaningful when the robust sigma collapses


def first(cands, hs):
    return next((c for c in cands if c in hs), None)


def rowmax(df, cols, valid=None):
    if not cols:
        return np.full(len(df), np.nan)
    a = df[cols].apply(pd.to_numeric, errors="coerce").to_numpy(float)
    a = np.where(np.isfinite(a), a, np.nan)
    if valid:
        a = np.where((a > valid[0]) & (a < valid[1]), a, np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return np.nanmax(a, axis=1)


def _header(path: Path) -> list[str]:
    """Column names of a CSV, or of the union of the partitions of a per-unit store folder."""
    if path.is_dir():
        import pyarrow.parquet as pq
        return list(dict.fromkeys(n for p in sorted((path / "parquet").glob("TP=*/data.parquet")) for n in pq.read_schema(p).names))
    return pd.read_csv(path, nrows=0).columns.tolist()


def _read_cols(path: Path, cols: list[str]) -> pd.DataFrame:
    if path.is_dir():
        import pyarrow.parquet as pq
        frames = []
        for p in sorted((path / "parquet").glob("TP=*/data.parquet")):
            have = set(pq.read_schema(p).names)
            frames.append(pq.read_table(p, columns=[c for c in cols if c in have]).to_pandas())
        return pd.concat(frames, ignore_index=True)
    return pd.read_csv(path, usecols=cols, low_memory=False)


def build_metrics(path: Path) -> pd.DataFrame:
    """One row per CSV row (or per unit of a store folder): VID/Lot/Prog + <dom>|upm, <dom>|sicc, <dom>|vmin|<f>, <dom>|dts|<f>."""
    hdr = _header(path)
    hs = set(hdr)
    vid, lot, prog = first(VID_C, hs), first(LOT_C, hs), first(PROG_C, hs)
    found = {d["name"]: {"sicc": [], "vmin": defaultdict(list), "dts": defaultdict(list)} for d in DOMAINS}
    for c in hdr:
        m = SICC_RX.search(c)
        if m:
            for d in DOMAINS:
                if re.fullmatch(d["sicc"], m["tok"]):
                    found[d["name"]]["sicc"].append(c)
        m = VMIN_RX.search(c)
        if m:
            for d in DOMAINS:
                if d["vmin"] and m["tok"] == d["vmin"]:
                    found[d["name"]]["vmin"][m["f"]].append(c)
        m = DTS_RX.match(c)
        if m:
            for d in DOMAINS:
                if d["dts"] and re.fullmatch(d["dts"], m["dom"]):
                    found[d["name"]]["dts"][m["f"]].append(c)
    use = {x for x in (vid, lot, prog) if x}
    use |= {c for c, _ in UPM.values() if c in hs}
    for f in found.values():
        use |= set(f["sicc"]) | {c for v in f["vmin"].values() for c in v} | {c for v in f["dts"].values() for c in v}
    df = _read_cols(path, sorted(use))
    out = {"VID": df[vid].astype(str).str.strip().to_numpy(),
           "Lot": (df[lot].fillna("").astype(str).str.strip().to_numpy() if lot else np.full(len(df), "")),
           "Prog": (df[prog].fillna("").astype(str).str.strip().to_numpy() if prog else np.full(len(df), ""))}
    upm_x = {}
    for pu, (col, div) in UPM.items():
        if col in hs:
            x = pd.to_numeric(df[col], errors="coerce").to_numpy(float)
            upm_x[pu] = x / div if div else x
    for d in DOMAINS:
        n, f = d["name"], found[d["name"]]
        out[f"{n}|upm"] = upm_x.get(d["pu"], np.full(len(df), np.nan))
        s = rowmax(df, f["sicc"])
        out[f"{n}|sicc"] = np.where(s > 0, s, np.nan)
        for fr, cols in f["vmin"].items():
            out[f"{n}|vmin|{fr}"] = rowmax(df, cols, VMIN_VALID)
        for fr, cols in f["dts"].items():
            out[f"{n}|dts|{fr}"] = rowmax(df, cols)
    res = pd.DataFrame(out)
    print(f"  {path.name}: {len(res)} rows")
    return res


def pick_frequency(name, pop, sel):
    """Highest frequency with Vmin and DTS available for >=20 % of the population and >=50 % of the selected rows."""
    freqs = sorted({c.split("|")[2] for c in pop.columns if c.startswith(f"{name}|vmin|")}, key=float, reverse=True)
    rows = []
    for fr in freqs:
        cov = {}
        for tag, df in (("pop", pop), ("sel", sel)):
            v, t = f"{name}|vmin|{fr}", f"{name}|dts|{fr}"
            ok = df[v].notna() & (df[t].notna() if t in df else True)
            cov[tag] = float(ok.mean()) if len(df) else 0.0
        rows.append((fr, cov["pop"], cov["sel"]))
    chosen = next((r for r in rows if r[1] >= 0.2 and r[2] >= 0.5), None) or next((r for r in rows if r[2] > 0), None)
    return chosen, rows


def finalize(df, chosen):
    df = df.copy()
    for n, ch in chosen.items():
        if ch:
            df[f"{n}|vmin"] = df[f"{n}|vmin|{ch[0]}"]
            df[f"{n}|dts"] = df[f"{n}|dts|{ch[0]}"] if f"{n}|dts|{ch[0]}" in df else np.nan
    return df


def robust_stats(v):
    v = v[np.isfinite(v)]
    med = float(np.median(v))
    mad = 1.4826 * float(np.median(np.abs(v - med)))
    sd = mad if mad > 0 else float(np.std(v))
    return dict(n=len(v), mean=float(np.mean(v)), median=med, sigma=sd, p90=float(np.percentile(v, 90)),
                p95=float(np.percentile(v, 95)), p99=float(np.percentile(v, 99)), sorted=np.sort(v))


def pct_rank(st, v):
    return 100.0 * np.searchsorted(st["sorted"], v, side="right") / len(st["sorted"]) if np.isfinite(v) else np.nan


def hover_ids(df):
    return np.column_stack([df["VID"], df["Lot"], df["Prog"]])


def make_domain_figure(name, kinds, chosen, pop, sel, groups, sug_vids, stats):
    fr = chosen[1] if False else (chosen[name][0] if chosen.get(name) else None)
    k = len(kinds)
    titles = []
    for kind in kinds:
        st = stats[(name, kind)]
        lab = KINDS[kind] + (f" @ {fr} GHz" if kind in ("vmin", "dts") and fr else "")
        x = pop[f"{name}|upm"].to_numpy(float)
        y = pop[f"{name}|{kind}"].to_numpy(float)
        ok = np.isfinite(x) & np.isfinite(y)
        r2 = np.corrcoef(x[ok], y[ok])[0, 1] ** 2 if ok.sum() > 5 else float("nan")
        titles.append(f"{lab} vs UPM (pop n={int(ok.sum())}, R2={r2:.2f})")
    fig = make_subplots(rows=1, cols=k, subplot_titles=titles, horizontal_spacing=0.06)
    sets = [
        ("Population", pop, "rgba(140,140,140,0.35)", 4, "circle", None, 0),
        ("To choose from", sel[groups == "To choose from"], "#1f77b4", 8, "circle", "white", 1),
        ("Suggested tail units", sel[sel["VID"].isin(sug_vids)], "#ff7f0e", 15, "circle-open", "#ff7f0e", 2.5),
        ("Passed", sel[groups == "Passed"], "#2ca02c", 17, "star", "black", 1),
        ("Failed", sel[groups == "Failed"], "#d62728", 15, "x", "#d62728", 3),
    ]
    for j, kind in enumerate(kinds, start=1):
        lab = KINDS[kind] + (f" @ {fr} GHz" if kind in ("vmin", "dts") and fr else "")
        fmt = ".1f" if kind == "dts" else ".4f" if kind == "vmin" else ".4g"
        # population regression
        x = pop[f"{name}|upm"].to_numpy(float)
        y = pop[f"{name}|{kind}"].to_numpy(float)
        ok = np.isfinite(x) & np.isfinite(y)
        if ok.sum() > 5:
            a, b = np.polyfit(x[ok], y[ok], 1)
            xs = np.array([np.nanmin(x[ok]), np.nanmax(x[ok])])
            fig.add_trace(go.Scatter(x=xs, y=a * xs + b, mode="lines", line=dict(color="black", width=1.5, dash="dash"),
                                     name="Population fit", legendgroup="fit", showlegend=(j == 1), hoverinfo="skip"), row=1, col=j)
        for sname, df, color, size, symbol, outline, lw in sets:
            xx = df[f"{name}|upm"].to_numpy(float)
            yy = df[f"{name}|{kind}"].to_numpy(float)
            m = np.isfinite(xx) & np.isfinite(yy)
            if not m.any():
                continue
            d = df[m]
            marker = dict(color=color, size=size, symbol=symbol)
            if symbol.endswith("open") or symbol == "x":
                marker["line"] = dict(color=color, width=lw)
            elif outline:
                marker["line"] = dict(color=outline, width=lw)
            fig.add_trace(go.Scatter(
                x=xx[m], y=yy[m], mode="markers", marker=marker, name=sname, legendgroup=sname, showlegend=(j == 1),
                customdata=hover_ids(d),
                hovertemplate="<b>Visual ID: %{customdata[0]}</b><br>Lot %{customdata[1]} | %{customdata[2]}<br>UPM: %{x:.4f}<br>"
                              + lab + ": %{y:" + fmt + "}<extra>" + sname + "</extra>",
                hoverlabel=dict(bgcolor="white", font=dict(size=13)),
            ), row=1, col=j)
        fig.update_xaxes(title_text="UPM (normalised)", row=1, col=j)
        fig.update_yaxes(title_text=lab, row=1, col=j)
    fig.update_layout(height=560, margin=dict(l=60, r=20, t=60, b=50), hovermode="closest", template="plotly_white",
                      legend=dict(orientation="h", y=-0.18, x=0.5, xanchor="center"))
    return fig


def fmt_val(kind, v):
    if not np.isfinite(v):
        return "-"
    return f"{v:.1f}" if kind == "dts" else f"{v:.4f}" if kind == "vmin" else f"{v:.4g}"


KIND_LAB = {"sicc": "SICC", "vmin": "Vmin", "dts": "DTS", "upm": "FEM"}
FEM_DOMAINS = {"Atom", "SA-Atom", "GT"}  # one FEM (UPM) column per power unit: U5 (Atom, shared with Core), U2 (SA-Atom, shared with NPU/SAQ), U4 (GT)


def coverage_select(unit, metrics, stats, n_pick, tail_p):
    """Greedy set cover: every metric (domain x SICC/Vmin/DTS/FEM) gets >= 1 selected unit at/above P<tail_p>, then >= 2, ... until n_pick.
    A metric with no candidate at/above the threshold is covered by its best available candidate (marked weak)."""
    cand = unit[unit["Group"] == "To choose from"].reset_index(drop=True)
    P, S, tail, weak = {}, {}, {}, set()
    for m in metrics:
        n, k = m
        v = cand[f"{n}|{k}"].to_numpy(float)
        st = stats[m]
        p = np.array([pct_rank(st, x) for x in v], float)
        z = np.nan_to_num(np.clip((v - st["median"]) / st["sigma"], 0, 6))
        fin = np.nan_to_num(p, nan=-1.0)
        t = fin >= tail_p
        n_real = int(t.sum())
        if not t.any() and (fin >= 0).any():
            t[int(fin.argmax())] = True
            weak.add(m)
        P[m], tail[m], S[m] = p, t, t * (1.0 + z / 6.0)
        stats[m]["n_cand_tail"] = n_real
    cover = {m: 0 for m in metrics}
    sel, level = [], 1
    tie = cand["TailScore"].to_numpy(float) * 1e-6
    while len(sel) < n_pick and level <= 6:
        need = [m for m in metrics if cover[m] < level]
        if not need:
            level += 1
            continue
        g = sum(S[m] for m in need) + tie
        g[sel] = -1.0
        i = int(g.argmax())
        if sum(S[m][i] for m in need) <= 0:
            level += 1
            continue
        sel.append(i)
        for m in metrics:
            cover[m] += int(tail[m][i])
    if len(sel) < n_pick:  # fill by overall tail score
        rest = [i for i in cand["TailScore"].argsort()[::-1] if i not in sel]
        sel += rest[: n_pick - len(sel)]
    info = []
    for m in metrics:
        hits = [(cand.at[i, "VID"], P[m][i]) for i in sel if tail[m][i]]
        info.append(dict(metric=m, weak=m in weak, n_cand_tail=stats[m]["n_cand_tail"], hits=hits))
    return cand.iloc[sel], info


def extreme_select(unit, metrics, stats, n_pick, extreme_p, prio_domains, prio_n, prio_max):
    """Extreme-tail selection with emphasis on priority domains.
    A unit is extreme on a metric if its population percentile >= extreme_p (relaxed to the k-th best candidate when fewer than k candidates reach it).
    Stage 1: every priority metric (SICC / Vmin / DTS of the priority domains) gets >= prio_n extreme units, every other metric >= 1.
    Stage 2: priority up to prio_max, others >= 2.  Stage 3: others >= 3.  Remaining slots are filled by overall tail score."""
    cand = unit[unit["Group"] == "To choose from"].reset_index(drop=True)
    P, S, tail, thr, prio = {}, {}, {}, {}, {}
    for m in metrics:
        n, k = m
        v = cand[f"{n}|{k}"].to_numpy(float)
        st = stats[m]
        p = np.array([pct_rank(st, x) for x in v], float)
        fin = np.nan_to_num(p, nan=-1.0)
        prio[m] = n in prio_domains and k in ("sicc", "vmin", "dts")
        k_need = prio_n if prio[m] else 1
        nvalid = int((fin >= 0).sum())
        order = np.sort(fin)[::-1]
        th = min(extreme_p, float(order[min(k_need, nvalid) - 1])) if nvalid else extreme_p
        t = (fin >= th) & (fin >= 0)
        z = np.nan_to_num(np.clip((v - st["median"]) / st["sigma"], 0, 6))
        P[m], tail[m], thr[m], S[m] = p, t, th, t * (1.0 + z / 6.0) * (3.0 if prio[m] else 1.0)
        stats[m]["n_cand_tail"] = int(t.sum())
    cover = {m: 0 for m in metrics}
    sel = []
    tie = cand["TailScore"].to_numpy(float) * 1e-6
    for p_t, o_t in ((prio_n, 1), (prio_max, 2), (prio_max, 3)):
        target = {m: (p_t if prio[m] else o_t) for m in metrics}
        while len(sel) < n_pick:
            need = [m for m in metrics if cover[m] < target[m]]
            if not need:
                break
            g = sum(S[m] for m in need) + tie
            g[sel] = -1.0
            i = int(g.argmax())
            if sum(S[m][i] for m in need) <= 0:
                break
            sel.append(i)
            for m in metrics:
                cover[m] += int(tail[m][i])
    if len(sel) < n_pick:
        rest = [i for i in cand["TailScore"].argsort()[::-1] if i not in sel]
        sel += rest[: n_pick - len(sel)]
    info = []
    for m in metrics:
        hits = [(cand.at[i, "VID"], P[m][i]) for i in sel if tail[m][i]]
        info.append(dict(metric=m, weak=thr[m] < extreme_p, n_cand_tail=stats[m]["n_cand_tail"], hits=hits, thr=thr[m], prio=prio[m]))
    return cand.iloc[sel], info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selection-csv", default=str(SEL_CSV))
    ap.add_argument("--all-csv", default=None, help="CSV or per-unit store folder that holds the selected units (default: the Parquet_store_full store, else the latest By-Class-TP-final_ALL file)")
    ap.add_argument("--out-dir", default=str(SEL_CSV.parent))
    ap.add_argument("--n-suggest", type=int, default=15)
    ap.add_argument("--units-file", default=None, help="text file with one candidate Visual ID per line; selection rows are then taken from the ALL csv (Group = 'To choose from') instead of --selection-csv")
    ap.add_argument("--pop-days", type=int, default=None, help="with --units-file: population = By-Class-TP-final NVLAX62A0H25*.csv files modified within the last N days (default 30)")
    ap.add_argument("--stem", default="2026_46_tail_unit_selection", help="output file name stem")
    ap.add_argument("--select-mode", choices=["score", "coverage", "extreme"], default="score",
                    help="score: top units by summed SICC+DTS z-score; coverage: every domain x parameter (SICC, Vmin, DTS, FEM) gets tail units; "
                         "extreme: extreme-tail units (>= --extreme-p), priority domains get --priority-n..--priority-max units per parameter, the rest is shared by the other parameters")
    ap.add_argument("--extreme-p", type=float, default=97.5, help="extreme mode: population percentile a unit must reach (relaxed per metric if too few candidates)")
    ap.add_argument("--priority-domains", default="NPU,SAQ", help="extreme mode: comma-separated priority domains")
    ap.add_argument("--priority-n", type=int, default=3, help="extreme mode: minimum extreme units per priority parameter")
    ap.add_argument("--priority-max", type=int, default=4, help="extreme mode: target upper bound per priority parameter")
    args = ap.parse_args()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    all_csv = Path(args.all_csv) if args.all_csv else (STORE_DIR if (STORE_DIR / "parquet").is_dir() else sorted(ALL_DIR.glob("Vmin_ByClassTP_ALL_*.csv"))[-1])
    pop_desc = "By-Class-TP-final NVLAX62A0H25H00S6 and NVLAX62A0H25G0 (+ matching rows of %s)" % all_csv.name

    print("Loading selection list / data ...")
    if args.units_file:
        vids = [l.strip() for l in Path(args.units_file).read_text().splitlines() if l.strip()]
        selk = pd.DataFrame({"VID": sorted(set(vids))})
        allm = build_metrics(all_csv)
        allm = allm[allm["VID"].isin(set(vids))].drop_duplicates(["VID", "Lot"], keep="last")
        sel = allm.assign(Group="To choose from")
    else:
        selk = pd.read_csv(args.selection_csv, usecols=["VISUAL_ID", "Group", "Lot_CLASSHOT"], dtype=str)
        selk = selk.rename(columns={"VISUAL_ID": "VID", "Lot_CLASSHOT": "Lot"}).fillna("")
        selk["VID"] = selk["VID"].str.strip()
        selk["Lot"] = selk["Lot"].str.strip()
        allm = build_metrics(all_csv).drop_duplicates(["VID", "Lot"], keep="last")
        sel = allm.merge(selk.drop_duplicates(["VID", "Lot"]), on=["VID", "Lot"], how="inner")
    missing = set(selk["VID"]) - set(sel["VID"])
    print(f"  selection rows matched: {len(sel)} of {len(selk)} ({sel['VID'].nunique()} units); missing units: {sorted(missing)}")
    sel_vids = set(selk["VID"])

    print("Loading population ...")
    if args.units_file:
        import time
        days = args.pop_days or 30
        cutoff = time.time() - days * 86400
        files = sorted(p for p in (WEEKLY / "By-Class-TP-final").glob("NVLAX62A0H25*.csv") if p.stat().st_mtime >= cutoff)
        print(f"  population files modified in the last {days} days: {[p.name for p in files]}")
        pops = [build_metrics(p) for p in files]
        pop_desc = f"By-Class-TP-final files pulled in the last {days} days ({', '.join(p.stem for p in files)})"
    else:
        pops = [build_metrics(p) for p in POP_CSVS]
        pops.append(allm[allm["Prog"].str.contains(POP_PROGRAM_RX) & ~allm["VID"].isin(sel_vids)])
    pop = pd.concat(pops, ignore_index=True).drop_duplicates(["VID", "Lot"], keep="last")
    pop = pop[~pop["VID"].isin(sel_vids)].reset_index(drop=True)
    print(f"  population rows (deduped on VID+Lot, selected units excluded): {len(pop)}")

    chosen, cov_rows = {}, {}
    for d in DOMAINS:
        n = d["name"]
        if d["vmin"]:
            chosen[n], cov_rows[n] = pick_frequency(n, pop, sel)
        else:
            chosen[n], cov_rows[n] = None, []
    pop, sel = finalize(pop, chosen), finalize(sel, chosen)
    groups = sel["Group"].reset_index(drop=True)
    sel = sel.reset_index(drop=True)

    metrics = []  # (domain, kind)
    stats = {}
    for d in DOMAINS:
        n = d["name"]
        for kind in (("sicc", "vmin", "dts") + (("upm",) if args.select_mode in ("coverage", "extreme") and n in FEM_DOMAINS else ())):
            col = f"{n}|{kind}"
            if col not in pop or pop[col].notna().sum() < 30 or not sel[col].notna().any():
                continue
            metrics.append((n, kind))
            stats[(n, kind)] = robust_stats(pop[col].to_numpy(float))
            stats[(n, kind)]["coverage"] = float(pop[col].notna().mean())
            if kind == "dts":
                stats[(n, kind)]["sigma"] = max(stats[(n, kind)]["sigma"], DTS_SIGMA_FLOOR)
    print("Frequencies used:", {k: (v[0] if v else None) for k, v in chosen.items()})

    # ---- tail score per unit (SICC and DTS vs the population; Vmin is reported only)
    num = [c for c in sel.columns if c.startswith(tuple(f"{d['name']}|" for d in DOMAINS)) and sel[c].dtype.kind == "f"]
    unit = sel.groupby("VID").agg({**{c: "mean" for c in num}, "Group": "first", "Lot": lambda s: ";".join(sorted(set(s))),
                                   "Prog": lambda s: ";".join(sorted(set(s)))}).reset_index()
    score, flags, nflag = [], [], []
    for _, u in unit.iterrows():
        sc, fl = 0.0, []
        for (n, kind) in metrics:
            st = stats[(n, kind)]
            if kind in ("vmin", "upm") or st["coverage"] < MIN_SCORE_COVERAGE:
                continue
            v = u[f"{n}|{kind}"]
            if not np.isfinite(v):
                continue
            z = (v - st["median"]) / st["sigma"]
            sc += float(np.clip(z, 0, 6))
            p = pct_rank(st, v)
            if p >= TAIL_P:
                fl.append(f"{n} {'SICC' if kind == 'sicc' else 'DTS'} (P{p:.0f})")
        score.append(sc)
        flags.append(", ".join(fl))
        nflag.append(len(fl))
    unit["TailScore"], unit["TailFlags"], unit["NTailFlags"] = score, flags, nflag
    unit["HasFlag"] = unit["NTailFlags"] > 0  # units with at least one value at/above the population P90 rank first
    cov_info = None
    if args.select_mode in ("coverage", "extreme"):
        # flags over every parameter (SICC, Vmin, DTS, FEM) at/above the population P90 (extreme mode: at/above --extreme-p)
        flag_p = args.extreme_p if args.select_mode == "extreme" else TAIL_P
        fl2, nf2 = [], []
        for _, u in unit.iterrows():
            fl = []
            for (n, kind) in metrics:
                p = pct_rank(stats[(n, kind)], u[f"{n}|{kind}"])
                if np.isfinite(p) and p >= flag_p:
                    fl.append(f"{n} {KIND_LAB[kind]} (P{p:.1f})")
            fl2.append(", ".join(fl))
            nf2.append(len(fl))
        unit["TailFlags"], unit["NTailFlags"] = fl2, nf2
        if args.select_mode == "extreme":
            suggested, cov_info = extreme_select(unit, metrics, stats, args.n_suggest, args.extreme_p,
                                                 {x.strip() for x in args.priority_domains.split(",") if x.strip()}, args.priority_n, args.priority_max)
        else:
            suggested, cov_info = coverage_select(unit, metrics, stats, args.n_suggest, TAIL_P)
    else:
        cand = unit[unit["Group"] == "To choose from"].sort_values(["HasFlag", "TailScore", "NTailFlags"], ascending=False)
        suggested = cand.head(args.n_suggest)
    sug_vids = set(suggested["VID"])
    unit = unit.sort_values("TailScore", ascending=False)

    # ---- CSV outputs
    rows = []
    for _, u in unit.iterrows():
        r = {"VISUAL_ID": u["VID"], "Group": u["Group"], "Suggested": u["VID"] in sug_vids, "TailScore": round(u["TailScore"], 2),
             "NTailFlags": u["NTailFlags"], "TailFlags": u["TailFlags"], "Lot": u["Lot"], "Program": u["Prog"]}
        for (n, kind) in metrics:
            v = u[f"{n}|{kind}"]
            r[f"{n}_{kind.upper()}"] = v
            r[f"{n}_{kind.upper()}_pctile"] = pct_rank(stats[(n, kind)], v)
        rows.append(r)
    all_df = pd.DataFrame(rows)
    stem = args.stem
    all_df.to_csv(out_dir / f"{stem}_all_selected_units.csv", index=False)
    all_df[all_df["Suggested"]].to_csv(out_dir / f"{stem}_suggested.csv", index=False)
    pd.DataFrame([{"Domain": n, "Parameter": k, "Freq_GHz": (chosen[n][0] if chosen.get(n) and k in ("vmin", "dts") else ""),
                   **{q: s[q] for q in ("n", "mean", "median", "sigma", "p90", "p95", "p99")}} for (n, k), s in stats.items()]
                 ).to_csv(out_dir / f"{stem}_population_stats.csv", index=False)

    # ---- figures
    figs = []
    for d in DOMAINS:
        n = d["name"]
        kinds = [k for k in ("sicc", "vmin", "dts") if (n, k) in stats]
        if not kinds:
            continue
        fig = make_domain_figure(n, kinds, chosen, pop, sel, groups, sug_vids, stats)
        figs.append((n, fig.to_html(full_html=False, include_plotlyjs=False, div_id=f"fig_{n}", config={"responsive": True, "displaylogo": False})))

    # ---- summary tab
    def cell(kind, st, v):
        p = pct_rank(st, v)
        cls = "p3" if p >= 97.5 else "p2" if p >= TAIL_P else ""
        return f'<td class="{cls}">{fmt_val(kind, v)}<span class="pc">{"" if not np.isfinite(p) else f"P{p:.0f}"}</span></td>'

    def vmin_fallback(n, u):
        """Unit has no Vmin at the target (highest) frequency: highest lower frequency with a Vmin, its value and population percentile at that frequency."""
        tgt = float(chosen[n][0])
        for fr in sorted({c.split("|")[2] for c in u.index if c.startswith(f"{n}|vmin|")}, key=float, reverse=True):
            if float(fr) < tgt and np.isfinite(u[f"{n}|vmin|{fr}"]):
                v = float(u[f"{n}|vmin|{fr}"])
                pv = pop[f"{n}|vmin|{fr}"].to_numpy(float)
                pv = np.sort(pv[np.isfinite(pv)])
                p = 100.0 * np.searchsorted(pv, v, side="right") / len(pv) if len(pv) >= 30 else float("nan")  # too few population points -> no percentile
                return fr, v, p
        return None

    def unit_cell(n, k, u):
        v = u[f"{n}|{k}"]
        if k == "vmin" and chosen.get(n) and not np.isfinite(v):
            fb = vmin_fallback(n, u)
            if fb:
                fr, fv, fp = fb
                return (f'<td class="fb">{fv:.4f}<span class="pc">{"" if not np.isfinite(fp) else f"P{fp:.0f}"}</span>'
                        f'<br><small>no Vmin @ {chosen[n][0]}; highest pass @ {fr} GHz</small></td>')
            return f'<td class="fb">-<br><small>no Vmin at any frequency</small></td>'
        return cell(k, stats[(n, k)], v)

    def unit_row(u, cls=""):
        return (f'<tr class="{cls}"><td class="l"><b>{u["VID"]}</b></td><td>{u["Group"]}</td><td>{u["Prog"]}</td><td>{u["TailScore"]:.1f}</td>'
                f'<td class="l fl">{u["TailFlags"]}</td>' + "".join(unit_cell(n, k, u) for (n, k) in metrics) + "</tr>")

    head1 = "".join(f'<th colspan="{sum(1 for (m, _) in metrics if m == d["name"])}">{d["name"]}</th>'
                    for d in DOMAINS if any(m == d["name"] for (m, _) in metrics))
    head2 = "".join(f'<th>{ {"sicc": "SICC V1", "vmin": "Vmin", "dts": "DTS", "upm": "FEM (UPM)"}[k] }' +
                    (f'<br><small>{chosen[n][0]} GHz</small>' if k in ("vmin", "dts") and chosen.get(n) else "") + "</th>"
                    for d in DOMAINS for (n, k) in metrics if n == d["name"])
    stat_rows = ""
    for lab, key in (("Population median", "median"), ("Population P90", "p90"), ("Population P95", "p95"), ("Population P99", "p99"), ("Population sigma (robust)", "sigma")):
        stat_rows += f'<tr class="stat"><td colspan="3" class="l">{lab}</td><td></td><td></td>' + "".join(
            f"<td>{fmt_val(k, stats[(n, k)][key])}</td>" for (n, k) in metrics) + "</tr>"
    body = "".join(unit_row(u) for _, u in suggested.iterrows())
    ref_units = unit[unit["Group"] != "To choose from"].sort_values("Group", ascending=False)  # Passed first, then Failed
    ref = "".join(unit_row(u, "refu") for _, u in ref_units.iterrows())
    freq_rows = "".join(
        f"<tr><td>{n}</td><td>{ch[0] if ch else 'n/a'}</td><td>{'' if not ch else f'{ch[1]*100:.0f}% / {ch[2]*100:.0f}%'}</td>"
        f"<td>{SICC_NOTE.get(n, '')}</td></tr>" for n, ch in chosen.items())
    cov_html = ""
    if cov_info:
        rows_c = ""
        for ci in cov_info:
            n, k = ci["metric"]
            lab = f"{n} {KIND_LAB[k]}" + (f" @ {chosen[n][0]} GHz" if k in ("vmin", "dts") and chosen.get(n) else "")
            hits = ", ".join(f"{v} (P{p:.1f})" for v, p in sorted(ci["hits"], key=lambda x: -x[1]))
            if "thr" in ci:
                note = ("PRIORITY; " if ci["prio"] else "") + (f"relaxed threshold (fewer candidates reach P{args.extreme_p:g})" if ci["weak"] else "")
                thr_c = f'<td>P{ci["thr"]:.1f}</td>'
            else:
                note = "best available: no candidate at/above P90" if ci["weak"] else ""
                thr_c = ""
            cls = "p3" if not ci["hits"] else ""
            rows_c += (f'<tr><td class="l">{lab}</td>{thr_c}<td>{ci["n_cand_tail"]}</td><td class="{cls}">{len(ci["hits"])}</td>'
                       f'<td class="l">{hits}</td><td class="l">{note}</td></tr>')
        thr_h = "<th>Extreme threshold</th>" if "thr" in cov_info[0] else ""
        mode_txt = (f"Selection mode = extreme: only extreme-tail units (population percentile &ge; P{args.extreme_p:g}, relaxed per parameter only when too few candidates reach it). "
                    f"Priority parameters ({args.priority_domains}: SICC, Vmin, DTS) get {args.priority_n}-{args.priority_max} extreme units each; the remaining units are shared by the other domains and parameters. "
                    if args.select_mode == "extreme" else "")
        cov_html = (f'<h3>Coverage of the {len(suggested)} selected units per parameter</h3><p>{mode_txt}Coverage selection: greedy set cover so that every domain x parameter '
                    f'(SICC V1, Vmin, Max DTS, FEM/UPM; high-side tail = value at or above the population P{TAIL_P:.0f}) has at least one selected unit, then a second, etc. '
                    f'FEM is one column per power unit (Atom = U5, shared with Core; SA-Atom = U2, shared with NPU and SAQ; GT = U4). '
                    f'Units without a value for a parameter cannot cover it. Score column is the SICC+DTS z-sum, used only as a tie-breaker.</p>'
                    f'<table class="small"><thead><tr><th>Parameter</th>{thr_h}<th>Candidates at/above threshold</th><th>Selected at/above threshold</th><th>Selected units (percentile)</th><th>Note</th></tr></thead><tbody>{rows_c}</tbody></table>')
    summary = f"""
<h3>Suggested tail units ({len(suggested)} of {int((unit['Group'] == 'To choose from').sum())} 'To choose from')</h3>
{cov_html}
<p>Score = sum over domains of the robust z-score (population median / MAD, clipped to 0..6) of SICC V1 and Max DTS; a flag is a value at or above the population P{TAIL_P:.0f}.
Cells show the unit value and its population percentile (orange &ge; P90, red &ge; P97.5). Vmin is shown for reference and is not part of the score; SA-Atom DTS (only ~12 % of the population has a value) is shown but not scored; DTS sigma is floored at {DTS_SIGMA_FLOOR:g} C.
Per-unit value of a multi-instance domain (Core / Atom) is the worst instance; a unit measured on two test programs is averaged.
A blue Vmin cell means the unit has no Vmin at the domain's highest frequency: it shows the Vmin at the highest lower frequency that has one, with its population percentile at that frequency.</p>
<div class="tw"><table><thead><tr><th rowspan="2">Visual ID</th><th rowspan="2">Group</th><th rowspan="2">Test program</th><th rowspan="2">Score</th><th rowspan="2">Tail flags</th>{head1}</tr><tr>{head2}</tr></thead>
<tbody>{stat_rows}<tr class="sep"><td colspan="{5 + len(metrics)}">Reference units (Passed / Failed)</td></tr>{ref}<tr class="sep"><td colspan="{5 + len(metrics)}">Suggested tail units</td></tr>{body}</tbody></table></div>
<h3>Setup</h3>
<table class="small"><thead><tr><th>Domain</th><th>Highest freq used (GHz)</th><th>Vmin+DTS coverage pop / selected</th><th>Note</th></tr></thead><tbody>{freq_rows}</tbody></table>
<p>Population: {len(pop)} unit-runs (deduped on Visual ID + Lot, selected units excluded) from {pop_desc}.
Selected units: {sel['VID'].nunique()} units / {len(sel)} runs from {all_csv.name} (same data as the selection CSV).
UPM: Core/Atom = {UPM['U1PU5'][0]} / {UPM['U1PU5'][1]:g}; SA-Atom, NPU, SAQ = FEM LVT ATOMALL 0.95V (U1.U2); GT = {UPM['U1PU4'][0]} / {UPM['U1PU4'][1]:g}.</p>
"""
    tabs = '<button class="tb active" onclick="showTab(\'sum\',this)">Summary</button>' + "".join(
        f'<button class="tb" onclick="showTab(\'{n}\',this)">{n}</button>' for n, _ in figs)
    panels = f'<div id="tab_sum" class="panel">{summary}</div>' + "".join(
        f'<div id="tab_{n}" class="panel" style="display:none"><p class="hint">Hover any point for its Visual ID. Click legend entries to hide / show groups.</p>{h}</div>'
        for n, h in figs)
    html = f"""<!doctype html><html><head><meta charset="utf-8"><title>NVLAX {stem}</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;margin:14px;color:#222}}.tb{{padding:7px 16px;margin-right:4px;border:1px solid #888;background:#eee;cursor:pointer;font-size:14px}}
.tb.active{{background:#1f77b4;color:#fff}}table{{border-collapse:collapse;font-size:12px}}th,td{{border:1px solid #ccc;padding:3px 6px;text-align:right}}th{{background:#f0f0f0}}
td.l{{text-align:left}}.fl{{max-width:360px;font-size:11px}}.p2{{background:#ffd9a8}}.p3{{background:#ff9d9d}}.pc{{color:#666;font-size:10px;margin-left:4px}}
tr.stat td{{background:#f7f7f7;font-style:italic}}td.fb{{background:#dbe9f7}}td.fb small{{color:#444;font-size:10px}}tr.refu td{{border-top:1px solid #999}}tr.sep td{{background:#ddd;text-align:left;font-weight:bold}}.tw{{overflow-x:auto}}.small td,.small th{{text-align:left}}.hint{{color:#666;font-size:12px}}</style>
<script>{get_plotlyjs()}</script></head><body><h2>NVLAX PVT unit selection - tail units vs population</h2><div>{tabs}</div><hr>{panels}
<script>function showTab(id,btn){{document.querySelectorAll('.panel').forEach(p=>p.style.display='none');document.querySelectorAll('.tb').forEach(b=>b.classList.remove('active'));
document.getElementById('tab_'+id).style.display='block';btn.classList.add('active');var g=document.getElementById('fig_'+id);if(g)Plotly.Plots.resize(g);}}</script></body></html>"""
    out = out_dir / f"{stem}.html"
    out.write_text(html, encoding="utf-8")
    print("HTML:", out)
    print(suggested[["VID", "Group", "Prog", "TailScore", "TailFlags"]].to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
