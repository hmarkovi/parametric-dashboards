"""NVLAX high-frequency (>=5 GHz) Core DTS analysis on official released Class TPs.

Q1: which limiting test instance / pattern is hottest (Scan vs Functional vs Array).
Q2: does one core (or pair) run consistently hotter than the others.

Source: By-Class-TP-final per-TP CSVs (ILAS_<dom>_<corner>_Flow<n>_Freq<f>_C<k>_{Vmin,Setter,MaxDTS_C,LP}).
DTS value = ILAS MaxDTS_C of the instance that set the Vmin (ILAS _Setter) for that unit/core/frequency.
"""
from __future__ import annotations

import argparse
import base64
import html
import io
import json
import re
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

SRC_DEFAULT = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull\By-Class-TP-final")
OUT_ROOT_DEFAULT = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull")

COL_RE = re.compile(
    r"^ILAS_(?P<dom>[A-Z]+)(?P<didx>\d+)_(?P<corner>FMIN|F\d+)_Flow(?P<flow>[^_]+)"
    r"_Freq(?P<freq>[0-9]+(?:\.[0-9]+)?)_C(?P<core>\d+)_(?P<metric>Vmin|Setter|MaxDTS_C|LP)$"
)
# Official released Class program: NVLAX62A0H<key>S<nnn>, key = 25<letter>x0 (25D00, 25D10, 25E00 ...). 25D01-style and ...X## engineering variants excluded.
OFFICIAL_RE = re.compile(r"^NVLAX62A0H(?P<key>25[D-Z][0-9]0)S(?P<seq>\d+)$")
DOMAIN_GROUPS = ["CR", "CRFCT", "CCF", "AT"]
CORE_GROUPS = ["CR", "CRFCT"]  # >= 5 GHz domains
MIN_FREQ = 5.0
CLASS_COLOR = {"Scan": "#1f77b4", "Functional": "#d62728", "Array": "#2ca02c", "Other": "#7f7f7f"}


def classify(setter: str) -> str:
    s = str(setter).upper()
    name = s.split("::")[-1]
    mod = s.split("::")[1] if s.count("::") >= 2 else ""
    toks = set(re.split(r"[^A-Z0-9]+", name)) | set(re.split(r"[^A-Z0-9]+", mod))
    if toks & {"SCN", "SCAN", "ATSPEED"}:
        return "Scan"
    if toks & {"FUN", "FUNCTIONAL", "SBFT", "MLC", "LS", "SLC"}:
        return "Functional"
    if toks & {"ARR", "ARRAY", "XSA"}:
        return "Array"
    return "Other"


def short_instance(setter: str) -> str:
    return str(setter).split("::")[-1]


def pattern_of(lp, core: int) -> str:
    """LP is '^'-joined; same convention as build_parametric_tabs.py: element [core] when >2 elements, else first."""
    parts = [x.strip() for x in str(lp).split("^")] if isinstance(lp, str) and lp else []
    if not parts:
        return "NA"
    k = core if (len(parts) > 2 and core < len(parts)) else 0
    return parts[k] or "NA"


def load_tp_file(path: Path, log: list[dict]) -> pd.DataFrame:
    hdr = pd.read_csv(path, nrows=0, encoding="utf-8-sig").columns.tolist()
    need_meta = [c for c in ["VISUAL_ID", "LOTFROMFS", "Program Name_CLASSHOT", "LOTS End Date Time_CLASSHOT"] if c in hdr]
    sel: dict[str, dict] = {}
    for c in hdr:
        m = COL_RE.match(c)
        if not m or m["dom"] not in DOMAIN_GROUPS:
            continue
        sel[c] = m.groupdict()
    wide = pd.read_csv(path, usecols=need_meta + list(sel), dtype=str, encoding="utf-8-sig", low_memory=False)
    n_raw = len(wide)
    wide = wide[wide["Program Name_CLASSHOT"].astype(str).str.match(OFFICIAL_RE)].copy()
    n_official = len(wide)
    if "LOTS End Date Time_CLASSHOT" in wide:
        wide = wide.sort_values("LOTS End Date Time_CLASSHOT")
    wide = wide.drop_duplicates(subset=["VISUAL_ID", "Program Name_CLASSHOT"], keep="last")
    n_unique = len(wide)

    # keep only columns that can be used: CR/CRFCT >= 5 GHz, CCF/AT reference (their top frequency)
    keep: dict[str, dict] = {}
    top_ref: dict[str, float] = {}
    for c, m in sel.items():
        f = float(m["freq"])
        if m["dom"] in ("CCF", "AT"):
            top_ref[m["dom"]] = max(top_ref.get(m["dom"], 0), f)
    for c, m in sel.items():
        f = float(m["freq"])
        if (m["dom"] in CORE_GROUPS and f >= MIN_FREQ) or (m["dom"] in top_ref and f == top_ref[m["dom"]]):
            keep[c] = m
    recs = []
    key_cols = {}
    for c, m in keep.items():
        k = (m["dom"], m["didx"], m["corner"], m["flow"], m["freq"], m["core"])
        key_cols.setdefault(k, {})[m["metric"]] = c
    meta = wide[need_meta].reset_index(drop=True)
    for k, cols in key_cols.items():
        if "MaxDTS_C" not in cols or "Setter" not in cols:
            continue
        d = pd.DataFrame(
            {
                "VisualID": meta["VISUAL_ID"],
                "Lot": meta.get("LOTFROMFS"),
                "FullProgram": meta["Program Name_CLASSHOT"],
                "DomainGroup": k[0],
                "Domain": k[0] + k[1],
                "Corner": k[2],
                "Flow": k[3],
                "FreqGHz": float(k[4]),
                "Core": int(k[5]),
                "DTS": pd.to_numeric(wide[cols["MaxDTS_C"]].values, errors="coerce"),
                "Setter": wide[cols["Setter"]].values,
                "Vmin": pd.to_numeric(wide[cols["Vmin"]].values, errors="coerce") if "Vmin" in cols else np.nan,
                "LP": wide[cols["LP"]].values if "LP" in cols else "",
            }
        )
        recs.append(d)
    long = pd.concat(recs, ignore_index=True) if recs else pd.DataFrame()
    n_obs_pre = len(long)
    long = long[long["DTS"].notna() & long["Setter"].notna() & (long["Setter"].astype(str).str.strip() != "") & (long["Setter"].astype(str).str.upper() != "NA")]
    log.append(
        {
            "file": path.name,
            "rows_raw": n_raw,
            "rows_official_program": n_official,
            "rows_unique_unit": n_unique,
            "obs_candidates": n_obs_pre,
            "obs_with_dts_and_setter": len(long),
        }
    )
    long["TP"] = OFFICIAL_RE.match(long["FullProgram"].iloc[0])["key"] if len(long) else path.stem
    return long


def pctl(q):
    return lambda x: float(np.percentile(x, q))


def summarize_instances(df: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    g = df.groupby(by, observed=True)["DTS"]
    out = g.agg(Obs="size", Median="median", Mean="mean", P90=pctl(90), Max="max").reset_index()
    out["Units"] = df.groupby(by, observed=True)["VisualID"].nunique().values
    return out


def core_offsets(df: pd.DataFrame) -> pd.DataFrame:
    """Per unit/freq/TP/domain-group: offset of each core DTS to the mean of the 4 cores (units with all 4 cores)."""
    keys = ["TP", "DomainGroup", "FreqGHz", "VisualID"]
    d = df.copy()
    d["Instance"] = d["Setter"].map(short_instance)
    cnt = d.groupby(keys)["Core"].transform("nunique")
    d = d[cnt == 4].copy()
    d["UnitMean"] = d.groupby(keys)["DTS"].transform("mean")
    d["Offset"] = d["DTS"] - d["UnitMean"]
    d["SameInstance"] = d.groupby(keys)["Instance"].transform("nunique") == 1
    d["IsHottest"] = d["DTS"] == d.groupby(keys)["DTS"].transform("max")
    d["HotShare"] = d["IsHottest"] / d.groupby(keys)["IsHottest"].transform("sum")
    return d


def core_table(off: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    g = off.groupby(by + ["Core"], observed=True)
    t = g.agg(Units=("VisualID", "nunique"), MedianDTS=("DTS", "median"), MedianOffset=("Offset", "median"), MeanOffset=("Offset", "mean"), SdOffset=("Offset", "std"), HottestShare=("HotShare", "mean")).reset_index()
    t["CI95"] = 1.96 * t["SdOffset"] / np.sqrt(t["Units"].clip(lower=1))
    return t


def fig_to_b64(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def img(b64: str) -> str:
    return f'<img src="data:image/png;base64,{b64}" style="max-width:100%">'


def df_html(df: pd.DataFrame, fmt: dict[str, str] | None = None, cls: str = "t") -> str:
    fmt = fmt or {}
    d = df.copy()
    for c, f in fmt.items():
        if c in d:
            d[c] = d[c].map(lambda v, f=f: (f.format(v) if pd.notna(v) else ""))
    return d.to_html(index=False, escape=True, classes=cls, border=0)


def plot_instances(df: pd.DataFrame, title: str, min_obs: int, top_n: int = 18) -> str | None:
    d = df.copy()
    d["Instance"] = d["Setter"].map(short_instance)
    d["Class"] = d["Setter"].map(classify)
    cnt = d.groupby("Instance")["DTS"].transform("size")
    d = d[cnt >= min_obs]
    if d.empty:
        return None
    order = d.groupby("Instance")["DTS"].median().sort_values(ascending=False).head(top_n).index.tolist()
    fig, ax = plt.subplots(figsize=(11, 0.42 * len(order) + 1.6))
    data = [d.loc[d["Instance"] == i, "DTS"].values for i in order][::-1]
    labs = [i for i in order][::-1]
    cls = [classify(d.loc[d["Instance"] == i, "Setter"].iloc[0]) for i in labs]
    bp = ax.boxplot(data, orientation="horizontal", patch_artist=True, showfliers=False, widths=0.6)
    for patch, c in zip(bp["boxes"], cls):
        patch.set_facecolor(CLASS_COLOR[c])
        patch.set_alpha(0.7)
    ax.set_yticks(range(1, len(labs) + 1))
    ax.set_yticklabels([f"{l}  (n={len(v)})" for l, v in zip(labs, data)], fontsize=7)
    ax.set_xlabel("MaxDTS_C of Vmin-setting instance (C)")
    ax.set_title(title, fontsize=9)
    ax.grid(axis="x", alpha=0.3)
    handles = [plt.Rectangle((0, 0), 1, 1, color=CLASS_COLOR[k], alpha=0.7) for k in ("Scan", "Functional", "Array")]
    ax.legend(handles, ["Scan", "Functional", "Array"], loc="lower right", fontsize=7)
    return fig_to_b64(fig)


def plot_core_offsets(tab: pd.DataFrame, title: str) -> str | None:
    if tab.empty:
        return None
    freqs = sorted(tab["FreqGHz"].unique())
    fig, ax = plt.subplots(figsize=(max(6, 1.5 * len(freqs) + 2), 3.6))
    w = 0.2
    colors = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728"]
    for ci in range(4):
        sub = tab[tab["Core"] == ci].set_index("FreqGHz").reindex(freqs)
        ax.bar(np.arange(len(freqs)) + (ci - 1.5) * w, sub["MeanOffset"], w, yerr=sub["CI95"], color=colors[ci], label=f"core {ci}", capsize=2)
    ax.axhline(0, color="k", lw=0.8)
    ax.set_xticks(range(len(freqs)))
    ax.set_xticklabels([f"{f:.1f}" for f in freqs])
    ax.set_xlabel("Frequency (GHz)")
    ax.set_ylabel("DTS offset vs unit 4-core mean (C)")
    ax.set_title(title, fontsize=9)
    ax.legend(fontsize=7, ncol=4)
    ax.grid(axis="y", alpha=0.3)
    return fig_to_b64(fig)


def heatmap_core(tab: pd.DataFrame, group: str, value: str, title: str) -> str | None:
    t = tab[tab["DomainGroup"] == group]
    if t.empty:
        return None
    freqs = sorted(t["FreqGHz"].unique())
    tps = sorted(t["TP"].unique())
    cols = [(f, c) for f in freqs for c in range(4)]
    mat = np.full((len(tps), len(cols)), np.nan)
    for i, tp in enumerate(tps):
        for j, (f, c) in enumerate(cols):
            v = t[(t["TP"] == tp) & (t["FreqGHz"] == f) & (t["Core"] == c)][value]
            if len(v):
                mat[i, j] = v.iloc[0]
    fig, ax = plt.subplots(figsize=(max(8, 0.32 * len(cols) + 2), 0.45 * len(tps) + 1.8))
    vmax = np.nanmax(np.abs(mat)) if value != "HottestShare" else 1
    if value == "HottestShare":
        im = ax.imshow(mat, aspect="auto", cmap="Reds", vmin=0, vmax=max(0.5, np.nanmax(mat)))
    else:
        im = ax.imshow(mat, aspect="auto", cmap="coolwarm", vmin=-vmax, vmax=vmax)
    ax.set_yticks(range(len(tps)))
    ax.set_yticklabels(tps)
    ax.set_xticks(range(len(cols)))
    ax.set_xticklabels([f"{f:.1f}\nC{c}" for f, c in cols], fontsize=6)
    for j in range(0, len(cols), 4):
        ax.axvline(j - 0.5, color="k", lw=0.8)
    for i in range(mat.shape[0]):
        for j in range(mat.shape[1]):
            if not np.isnan(mat[i, j]):
                ax.text(j, i, f"{mat[i, j]:.2f}" if value == "HottestShare" else f"{mat[i, j]:+.1f}", ha="center", va="center", fontsize=5.5)
    fig.colorbar(im, ax=ax, fraction=0.025)
    ax.set_title(title, fontsize=9)
    return fig_to_b64(fig)


CSS = """
body{font-family:Segoe UI,Arial,sans-serif;margin:16px;color:#222}
h1{font-size:20px}h2{font-size:16px;border-bottom:2px solid #444;padding-bottom:3px;margin-top:26px}h3{font-size:13px;margin:14px 0 4px}
table.t{border-collapse:collapse;font-size:11px;margin:4px 0}table.t th{background:#eee;padding:3px 6px;border:1px solid #ccc}
table.t td{padding:2px 6px;border:1px solid #ddd;text-align:right}table.t td:first-child{text-align:left}
.note{background:#fff8e1;border-left:4px solid #f5a623;padding:6px 10px;margin:8px 0;font-size:12px}
.kpi{background:#eef6ff;border-left:4px solid #1f77b4;padding:6px 10px;margin:8px 0;font-size:12px}
select{font-size:13px;padding:3px}.tp{display:none}.tp.on{display:block}
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(SRC_DEFAULT))
    ap.add_argument("--out-root", default=str(OUT_ROOT_DEFAULT))
    ap.add_argument("--min-obs", type=int, default=15, help="min observations for an instance to be ranked")
    a = ap.parse_args()
    src = Path(a.src)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = Path(a.out_root) / f"DTS_HighFreq_{stamp}"
    out.mkdir(parents=True, exist_ok=True)

    log: list[dict] = []
    frames = []
    for f in sorted(src.glob("NVLAX62A0H25*.csv")):
        if f.stat().st_size < 1000:
            continue
        print("loading", f.name, flush=True)
        d = load_tp_file(f, log)
        if len(d):
            frames.append(d)
    df = pd.concat(frames, ignore_index=True)
    df["Class"] = df["Setter"].map(classify)
    df["Instance"] = df["Setter"].map(short_instance)
    df = df[~df["TP"].isin(["25C00"])].copy()  # official 25C is before 25D
    df["Pattern"] = [pattern_of(lp, c) for lp, c in zip(df["LP"], df["Core"])]
    df = df.drop(columns=["LP"])
    df.to_csv(out / "dts_highfreq_points.csv", index=False)
    pd.DataFrame(log).to_csv(out / "load_log.csv", index=False)

    hi = df[(df["DomainGroup"].isin(CORE_GROUPS)) & (df["FreqGHz"] >= MIN_FREQ)]
    ref = df[df["DomainGroup"].isin(["CCF", "AT"])]
    print("rows", len(df), "highfreq", len(hi), "ref", len(ref))

    # ---------------- Q1 ----------------
    inst_tbl = summarize_instances(hi, ["TP", "DomainGroup", "FreqGHz", "Class", "Instance"])
    inst_tbl["ShareOfObs"] = inst_tbl["Obs"] / inst_tbl.groupby(["TP", "DomainGroup", "FreqGHz"])["Obs"].transform("sum")
    inst_tbl = inst_tbl.sort_values(["TP", "DomainGroup", "FreqGHz", "Median"], ascending=[True, True, True, False])
    inst_tbl.to_csv(out / "q1_instance_summary.csv", index=False)
    cls_tbl = summarize_instances(hi, ["TP", "DomainGroup", "FreqGHz", "Class"])
    cls_tbl["ShareOfObs"] = cls_tbl["Obs"] / cls_tbl.groupby(["TP", "DomainGroup", "FreqGHz"])["Obs"].transform("sum")
    cls_tbl.to_csv(out / "q1_class_summary.csv", index=False)
    cls_pool = summarize_instances(hi, ["DomainGroup", "FreqGHz", "Class"])
    cls_pool["ShareOfObs"] = cls_pool["Obs"] / cls_pool.groupby(["DomainGroup", "FreqGHz"])["Obs"].transform("sum")
    cls_pool.to_csv(out / "q1_class_summary_all_tp.csv", index=False)
    ref_tbl = summarize_instances(ref, ["TP", "DomainGroup", "FreqGHz", "Class"])
    ref_tbl.to_csv(out / "ref_ccf_atom_class_summary.csv", index=False)
    inst_pool = summarize_instances(hi, ["DomainGroup", "Class", "Instance"])
    inst_pool = inst_pool[inst_pool["Obs"] >= a.min_obs].sort_values("Median", ascending=False)
    inst_pool.to_csv(out / "q1_instance_summary_all_tp.csv", index=False)
    hp = hi[hi["Pattern"] != "NA"]
    pat_pool = summarize_instances(hp, ["DomainGroup", "Class", "Instance", "Pattern"])
    pat_pool = pat_pool[pat_pool["Obs"] >= max(5, a.min_obs // 3)].sort_values("Median", ascending=False)
    pat_pool.to_csv(out / "q1_instance_pattern_summary_all_tp.csv", index=False)
    pat_tp = summarize_instances(hp, ["TP", "DomainGroup", "Class", "Instance", "Pattern"])
    pat_tp.to_csv(out / "q1_instance_pattern_summary_by_tp.csv", index=False)

    # ---------------- Q2 ----------------
    off = core_offsets(hi)
    off[["TP", "DomainGroup", "FreqGHz", "VisualID", "Core", "DTS", "Instance", "Class", "UnitMean", "Offset", "SameInstance", "HotShare"]].to_csv(out / "q2_unit_core_offsets.csv", index=False)
    ct = core_table(off, ["TP", "DomainGroup", "FreqGHz"])
    ct.to_csv(out / "q2_core_offsets_by_tp_freq.csv", index=False)
    ct_pool = core_table(off, ["DomainGroup", "FreqGHz"])
    ct_pool.to_csv(out / "q2_core_offsets_all_tp.csv", index=False)

    # MaxDTS_C is the max die temperature during the setter TEST (not a per-core sensor): cores limited by the same instance read identical DTS.
    same_unit_abs = float(off.loc[off["SameInstance"], "Offset"].abs().max()) if off["SameInstance"].any() else float("nan")
    same_units = int(off.loc[off["SameInstance"]].groupby(["TP", "DomainGroup", "FreqGHz", "VisualID"]).ngroups)
    all_units = int(off.groupby(["TP", "DomainGroup", "FreqGHz", "VisualID"]).ngroups)

    # limiter mix per core (what actually drives the DTS difference)
    mix = off.groupby(["DomainGroup", "FreqGHz", "Core"]).agg(Units=("VisualID", "nunique"), FunctionalShare=("Class", lambda s: (s == "Functional").mean()), ScanShare=("Class", lambda s: (s == "Scan").mean()), MedianDTS=("DTS", "median"), MeanDTS=("DTS", "mean")).reset_index()
    mix.to_csv(out / "q2_core_limiter_mix.csv", index=False)
    mix_tp = off.groupby(["TP", "DomainGroup", "FreqGHz", "Core"]).agg(Units=("VisualID", "nunique"), FunctionalShare=("Class", lambda s: (s == "Functional").mean()), MeanDTS=("DTS", "mean")).reset_index()
    mix_tp.to_csv(out / "q2_core_limiter_mix_by_tp.csv", index=False)

    # consistency: for each (TP,group,freq) cell the core with highest / lowest MEAN offset (cells with >=30 units)
    ctc = ct[ct["Units"] >= 30]
    hot = ctc.loc[ctc.groupby(["TP", "DomainGroup", "FreqGHz"])["MeanOffset"].idxmax()]
    cold = ctc.loc[ctc.groupby(["TP", "DomainGroup", "FreqGHz"])["MeanOffset"].idxmin()]
    cons = hot.groupby(["DomainGroup", "Core"]).size().rename("CellsHottest").reset_index().merge(
        cold.groupby(["DomainGroup", "Core"]).size().rename("CellsCoolest").reset_index(), on=["DomainGroup", "Core"], how="outer"
    ).fillna(0)
    tot = hot.groupby("DomainGroup").size().rename("Cells").reset_index()
    cons = cons.merge(tot, on="DomainGroup")
    cons["HottestShare"] = cons["CellsHottest"] / cons["Cells"]
    cons["CoolestShare"] = cons["CellsCoolest"] / cons["Cells"]
    cons.to_csv(out / "q2_core_consistency.csv", index=False)

    # pair analysis: mean DTS of each core pair per unit (all 6 pairs); a pair is "hot" if both cores are above the unit mean
    pair_rows = []
    piv = off.pivot_table(index=["TP", "DomainGroup", "FreqGHz", "VisualID"], columns="Core", values="Offset")
    for i in range(4):
        for j in range(i + 1, 4):
            s = (piv[i] + piv[j]) / 2
            t = s.groupby(level=["DomainGroup", "FreqGHz"]).mean().reset_index(name="PairMeanOffset")
            t["Pair"] = f"C{i}+C{j}"
            pair_rows.append(t)
    pairs = pd.concat(pair_rows)
    pairs.to_csv(out / "q2_pair_offsets_all_tp.csv", index=False)

    tps = sorted(hi["TP"].unique())
    manifest = {
        "created": stamp,
        "source": str(src),
        "tps": tps,
        "official_program_rule": OFFICIAL_RE.pattern,
        "min_freq_ghz": MIN_FREQ,
        "dts_definition": "ILAS MaxDTS_C of the instance listed in ILAS _Setter (Vmin setter) per unit/core/frequency",
        "content_rule": {"Scan": "SCN/SCAN/ATSPEED", "Functional": "FUN/FUNCTIONAL/SBFT/MLC/LS/SLC", "Array": "ARR/ARRAY/XSA"},
        "observations_highfreq": int(len(hi)),
        "same_instance_max_abs_core_offset_C": same_unit_abs,
        "same_instance_unit_freq_cases": same_units,
        "all_unit_freq_cases": all_units,
        "units_highfreq": int(hi["VisualID"].nunique()),
        "load_log": log,
        "outputs": sorted(p.name for p in out.iterdir()),
    }

    # ---------------- HTML ----------------
    parts: list[str] = []
    fm = {"Median": "{:.1f}", "Mean": "{:.1f}", "P90": "{:.1f}", "Max": "{:.1f}", "ShareOfObs": "{:.1%}", "FreqGHz": "{:.1f}"}
    fo = {"MedianDTS": "{:.1f}", "MedianOffset": "{:+.2f}", "MeanOffset": "{:+.2f}", "CI95": "{:.2f}", "HottestShare": "{:.1%}", "FreqGHz": "{:.1f}"}

    summary = []
    summary.append(f"<div class='kpi'>Official released TPs (25D and later): <b>{', '.join(tps)}</b> &mdash; {hi['VisualID'].nunique():,} units, {len(hi):,} core/frequency observations at &ge;{MIN_FREQ:.1f} GHz (CR and CRFCT domains).</div>")
    summary.append("<div class='note'>DTS = ILAS <code>MaxDTS_C</code> of the instance that set the Vmin (ILAS <code>_Setter</code>), per unit, core and frequency. CR0..CR3 are the four cores (C0..C3). Scan = SCN/ATSPEED; Functional = FUN/SBFT/MLC/LS/SLC; Array = ARR/XSA. Only programs named NVLAX62A0H25&lt;key&gt;S&lt;nnn&gt; are kept (engineering ...X## variants excluded). CCF (max 4.9 GHz) and Atom (max 4.6 GHz) have no &ge;5 GHz data; they are shown at their top frequency for comparison only.</div>")

    # Q1 pooled
    summary.append("<h2>Q1 &mdash; Hottest limiting instance: Scan vs Functional vs Array (all released TPs pooled)</h2>")
    p = cls_pool[cls_pool["DomainGroup"] == "CR"].sort_values(["FreqGHz", "Median"], ascending=[True, False])
    summary.append("<h3>CR cores: DTS by content class and frequency</h3>" + df_html(p[["FreqGHz", "Class", "Obs", "Units", "ShareOfObs", "Median", "Mean", "P90", "Max"]], fm))
    ip = inst_pool[inst_pool["DomainGroup"] == "CR"].head(25)
    summary.append(f"<h3>Top 25 hottest instances by median DTS (CR, &ge;{a.min_obs} obs, all TPs and frequencies)</h3>" + df_html(ip[["Class", "Instance", "Obs", "Units", "Median", "Mean", "P90", "Max"]], fm))
    b = plot_instances(hi[hi["DomainGroup"] == "CR"], "CR >= 5 GHz: top instances by median DTS, all released TPs", a.min_obs, 22)
    if b:
        summary.append(img(b))
    pp = pat_pool[pat_pool["DomainGroup"] == "CR"].head(20)
    summary.append("<h3>Top 20 hottest instance + pattern (CR; pattern = ILAS LP element of the core's own index, all TPs)</h3>" + df_html(pp[["Class", "Instance", "Pattern", "Obs", "Units", "Median", "P90", "Max"]], fm))
    ipf = inst_pool[inst_pool["DomainGroup"] == "CRFCT"]
    if len(ipf):
        summary.append("<h3>CRFCT (5.4 GHz) hottest instances</h3>" + df_html(ipf.head(12)[["Class", "Instance", "Obs", "Units", "Median", "Mean", "P90", "Max"]], fm))
    rp = summarize_instances(ref, ["DomainGroup", "FreqGHz", "Class"]).sort_values(["DomainGroup", "Class"])
    summary.append("<h3>Reference (below 5 GHz): CCF and Atom at their top frequency, by content class</h3>" + df_html(rp[["DomainGroup", "FreqGHz", "Class", "Obs", "Units", "Median", "Mean", "P90", "Max"]], fm))

    # Q2 pooled
    summary.append("<h2>Q2 &mdash; Core-to-core shift (all released TPs pooled)</h2>")
    summary.append(f"<div class='note'><b>Interpretation limit:</b> ILAS <code>MaxDTS_C</code> is the max die temperature during the Vmin-setting <i>test</i>, not a per-core sensor. Check on this data: for the {same_units:,} unit/frequency cases (of {all_units:,}) where all 4 cores were limited by the same instance, the max |core offset| is {same_unit_abs:.2f} C, i.e. the cores read identical DTS. A core therefore only looks hotter when it is limited by a hotter instance (e.g. Functional SBFT instead of Scan). The tables below measure that: offset = core DTS minus the mean of the 4 cores of the same unit and frequency (units with all 4 cores only), plus the Functional share of each core's limiters.</div>")
    for grp in CORE_GROUPS:
        t_all = ct_pool[ct_pool["DomainGroup"] == grp]
        if t_all.empty:
            continue
        summary.append(f"<h3>{grp}: DTS offset vs unit 4-core mean (all units)</h3>" + img(plot_core_offsets(t_all, f"{grp}: core offset, all TPs (95% CI)")))
        mg = mix[mix["DomainGroup"] == grp].merge(t_all[["FreqGHz", "Core", "MeanOffset", "CI95", "HottestShare"]], on=["FreqGHz", "Core"])
        summary.append(df_html(mg[["FreqGHz", "Core", "Units", "MeanDTS", "MeanOffset", "CI95", "HottestShare", "FunctionalShare", "ScanShare"]], {"FreqGHz": "{:.1f}", "MeanDTS": "{:.1f}", "MeanOffset": "{:+.2f}", "CI95": "{:.2f}", "HottestShare": "{:.1%}", "FunctionalShare": "{:.1%}", "ScanShare": "{:.1%}"}))
    for grp in CORE_GROUPS:
        for val, ttl in (("MeanOffset", "mean DTS offset vs 4-core mean (C)"), ("HottestShare", "share of units where the core is the hottest")):
            hb = heatmap_core(ct, grp, val, f"{grp}: {ttl} by TP, frequency, core")
            if hb:
                summary.append(f"<h3>{grp}: {ttl} &mdash; consistency across TPs</h3>" + img(hb))
    cs = cons.sort_values(["DomainGroup", "CellsHottest"], ascending=[True, False])
    summary.append("<h3>How often each core has the highest / lowest mean offset (cells = TP x frequency, &ge;30 units)</h3>" + df_html(cs[["DomainGroup", "Core", "CellsHottest", "CellsCoolest", "Cells", "HottestShare", "CoolestShare"]], {"CellsHottest": "{:.0f}", "CellsCoolest": "{:.0f}", "HottestShare": "{:.0%}", "CoolestShare": "{:.0%}"}))
    pr = pairs[pairs["DomainGroup"] == "CR"].groupby("Pair")["PairMeanOffset"].mean().sort_values(ascending=False).reset_index()
    summary.append("<h3>CR core pairs: mean pair offset (all TPs, all frequencies)</h3>" + df_html(pr, {"PairMeanOffset": "{:+.2f}"}))

    # per TP sections
    sel_opts = ["<option value='ALL'>All released TPs (summary)</option>"] + [f"<option value='{tp}'>{tp}</option>" for tp in tps]
    tp_html = []
    for tp in tps:
        s = [f"<h2>{tp}: CR / CRFCT &ge;5 GHz</h2>"]
        sub = hi[hi["TP"] == tp]
        fp = sorted(set(sub["FullProgram"]))
        s.append(f"<div class='kpi'>Program: {', '.join(fp)} &mdash; {sub['VisualID'].nunique():,} units, {len(sub):,} observations</div>")
        for grp in CORE_GROUPS:
            g = sub[sub["DomainGroup"] == grp]
            if g.empty:
                continue
            s.append(f"<h3>{grp}: DTS by content class and frequency</h3>")
            c = cls_tbl[(cls_tbl["TP"] == tp) & (cls_tbl["DomainGroup"] == grp)].sort_values(["FreqGHz", "Median"], ascending=[True, False])
            s.append(df_html(c[["FreqGHz", "Class", "Obs", "Units", "ShareOfObs", "Median", "Mean", "P90", "Max"]], fm))
            bb = plot_instances(g, f"{tp} {grp}: instances ranked by median DTS", max(5, a.min_obs // 2), 16)
            if bb:
                s.append(img(bb))
            it = inst_tbl[(inst_tbl["TP"] == tp) & (inst_tbl["DomainGroup"] == grp) & (inst_tbl["Obs"] >= max(5, a.min_obs // 2))].sort_values("Median", ascending=False).head(15)
            s.append("<h3>Top 15 hottest instances (median)</h3>" + df_html(it[["FreqGHz", "Class", "Instance", "Obs", "Units", "ShareOfObs", "Median", "P90", "Max"]], fm))
            t_ = ct[(ct["TP"] == tp) & (ct["DomainGroup"] == grp)]
            if len(t_):
                s.append(f"<h3>{grp}: core offsets</h3>" + img(plot_core_offsets(t_, f"{tp} {grp}: core offset vs unit 4-core mean")))
                s.append(df_html(t_[["FreqGHz", "Core", "Units", "MedianDTS", "MedianOffset", "MeanOffset", "CI95", "HottestShare"]], fo))
        r_ = ref_tbl[ref_tbl["TP"] == tp]
        if len(r_):
            s.append("<h3>Reference (below 5 GHz): CCF / Atom top frequency by class</h3>" + df_html(r_[["DomainGroup", "FreqGHz", "Class", "Obs", "Units", "Median", "Mean", "P90", "Max"]], fm))
        tp_html.append(f"<div class='tp' id='tp_{tp}'>{''.join(s)}</div>")

    page = f"""<!doctype html><html><head><meta charset='utf-8'><title>NVLAX Core DTS high-frequency analysis</title><style>{CSS}</style></head><body>
<h1>NVLAX Core DTS &ge;5 GHz &mdash; hottest instance and core shift (official released TP 25D and later)</h1>
<div>View: <select id='sel' onchange='sw(this.value)'>{''.join(sel_opts)}</select></div>
<div class='tp on' id='tp_ALL'>{''.join(summary)}</div>
{''.join(tp_html)}
<script>function sw(v){{document.querySelectorAll('.tp').forEach(e=>e.classList.remove('on'));document.getElementById('tp_'+v).classList.add('on');window.scrollTo(0,0);}}</script>
</body></html>"""
    html_path = out / "NVLAX_Core_DTS_HighFreq_Analysis.html"
    html_path.write_text(page, encoding="utf-8")
    manifest["html"] = str(html_path)
    (out / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("HTML:", html_path)
    print(json.dumps({k: manifest[k] for k in ("tps", "observations_highfreq", "units_highfreq")}))


if __name__ == "__main__":
    main()
