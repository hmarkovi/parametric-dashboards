"""SICC V1 test-temperature bimodality vs hardware (NVLAX, CLASSHOT).

Reads the exact-program pull (Vmin_*.csv) which already carries the CLASSHOT
session hardware, adds HDMT Unit_Tester_ID from the UNITS_LIST HW CSV, optionally
adds Actuation Pan from a TRACE hardware-commonality CSV, fits a 2-component
Gaussian mixture per SICC V1 temperature domain, and tests the low-temperature
mode against every hardware level.

Outputs (in --out-dir):
  sicc_v1_temp_bimodality_report.html
  sicc_v1_temp_per_unit.csv         one row per unit (latest CLASSHOT row with temperature)
  sicc_v1_temp_hw_association.csv   one row per (domain group, hardware level, value)
  sicc_v1_temp_gmm_summary.csv      one row per domain
"""
import argparse
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from plotly.offline import get_plotlyjs
from plotly.subplots import make_subplots
from scipy import stats

DATA_ROOT = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull\Hardware_backfill_20261221")
DEFAULT_VMIN = DATA_ROOT / "M00S648" / "Vmin_20261221.csv"
DEFAULT_HW = DATA_ROOT / "HW_attributes_exact_NVLAX62A0H25M00S648_NVLAX62A0H25M10S649_20261221.csv"
HERE = Path(__file__).resolve().parent

TEMP_RE = re.compile(r"^VA-IN-NA-GSDS_D_S::PP_SICC_(U1PU\d)_CLASSHOT_(.+)-V1_Temperature$")

HW_LEVELS = {
    "Testing Entity (machine)": "Testing Entity_CLASSHOT",
    "HDMT Tester ID": "Unit_Tester_ID",
    "TIU (Interface Unit Id)": "Interface Unit Id_CLASSHOT",
    "TIU Personality Card": "TIU Personality Card ID_CLASSHOT",
    "Thermal Head": "Thermal Head Id_CLASSHOT",
    "Socket": "Socket Id_CLASSHOT",
    "Class Handler": "Class Handler Id_CLASSHOT",
    "Actuation Pan": "Actuation Pan",
    "Cell": "Cell",
    "Lot": "Lot_CLASSHOT",
    "End WW": "LOTS End WW_CLASSHOT",
}
MIN_N = 5


# --------------------------------------------------------------------------- GMM
def gmm2(x, mu_init=(94.0, 100.0), iters=1000, tol=1e-9):
    x = np.asarray(x, float)
    n = len(x)
    mu = np.array(mu_init, float)
    sd = np.array([1.5, 1.0])
    w = np.array([0.2, 0.8])
    floor = 0.05
    prev = -np.inf
    for _ in range(iters):
        pdf = np.stack([w[k] * stats.norm.pdf(x, mu[k], sd[k]) for k in range(2)])
        tot = pdf.sum(0) + 1e-300
        r = pdf / tot
        nk = r.sum(1) + 1e-12
        w = nk / n
        mu = (r * x).sum(1) / nk
        sd = np.sqrt((r * (x - mu[:, None]) ** 2).sum(1) / nk).clip(floor)
        ll = np.log(tot).sum()
        if abs(ll - prev) < tol:
            break
        prev = ll
    order = np.argsort(mu)
    mu, sd, w = mu[order], sd[order], w[order]
    pdf = np.stack([w[k] * stats.norm.pdf(x, mu[k], sd[k]) for k in range(2)])
    post_low = pdf[0] / (pdf.sum(0) + 1e-300)
    ll2 = np.log(pdf.sum(0) + 1e-300).sum()
    m1, s1 = x.mean(), max(x.std(), floor)
    ll1 = stats.norm.logpdf(x, m1, s1).sum()
    bic1 = -2 * ll1 + 2 * np.log(n)
    bic2 = -2 * ll2 + 5 * np.log(n)
    grid = np.linspace(mu[0], mu[1], 2001)
    pg = np.stack([w[k] * stats.norm.pdf(grid, mu[k], sd[k]) for k in range(2)])
    cut = grid[np.argmin(np.abs(pg[0] - pg[1]))]
    return dict(w=w, mu=mu, sd=sd, post_low=post_low, bic1=bic1, bic2=bic2, cut=cut, n=n)


def gmm_curve(g, grid):
    return [g["w"][k] * stats.norm.pdf(grid, g["mu"][k], g["sd"][k]) for k in range(2)]


# ------------------------------------------------------------------------ stats
def bh(p):
    p = np.asarray(p, float)
    n = len(p)
    if n == 0:
        return p
    o = np.argsort(p)
    q = np.empty(n)
    prev = 1.0
    for rank, i in enumerate(o[::-1]):
        k = n - rank
        prev = min(prev, p[i] * n / k)
        q[i] = prev
    return q


def association(df, flag, level_col):
    d = df[[level_col, flag]].dropna()
    d = d.astype({level_col: str})
    total_low, total = int(d[flag].sum()), len(d)
    rows = []
    for v, g in d.groupby(level_col):
        n, k = len(g), int(g[flag].sum())
        a, b, c, e = k, n - k, total_low - k, (total - total_low) - (n - k)
        _, p = stats.fisher_exact([[a, b], [c, e]])
        rows.append(dict(value=v, n=n, n_low=k, low_rate=k / n, rest_rate=(c / max(c + e, 1)), fisher_p=p))
    out = pd.DataFrame(rows)
    if out.empty:
        return out, None, None
    out["fdr_q"] = bh(out["fisher_p"].values)
    big = out[out["n"] >= MIN_N]
    chi_p = cramer = None
    if len(big) >= 2 and 0 < big["n_low"].sum() < big["n"].sum():
        tab = np.array([big["n_low"], big["n"] - big["n_low"]])
        try:
            chi2, chi_p, _, _ = stats.chi2_contingency(tab)
            cramer = float(np.sqrt(chi2 / tab.sum()))
        except ValueError:
            pass
    return out.sort_values("low_rate", ascending=False), chi_p, cramer


# ------------------------------------------------------------------------- load
def load(vmin_path, hw_path, trace_csv):
    hdr = pd.read_csv(vmin_path, nrows=0).columns.tolist()
    temp_cols = [c for c in hdr if TEMP_RE.match(c)]
    dom = {}
    for c in temp_cols:
        m = TEMP_RE.match(c)
        d = m.group(2)
        dom[d] = dict(
            temp=c,
            volt=c.replace("_Temperature", "_Voltage"),
            val=c.replace("_Temperature", "_Value"),
            unit=m.group(1),
        )
    meta = ["VISUAL_ID"] + [h for h in set(HW_LEVELS.values()) if h in hdr] + [
        "LOTS Seq Key_CLASSHOT", "LOTS End Date Time_CLASSHOT", "Program Name_CLASSHOT",
        "FUNCTIONAL_BIN_CLASSHOT", "INTERFACE_BIN_CLASSHOT",
    ]
    meta = [m for m in dict.fromkeys(meta) if m in hdr]
    use = meta + [v for d in dom.values() for v in (d["temp"], d["volt"], d["val"]) if v in hdr]
    df = pd.read_csv(vmin_path, usecols=use, low_memory=False)
    tcols = [d["temp"] for d in dom.values()]
    df = df[df[tcols].notna().any(axis=1)].copy()
    df["_end"] = pd.to_datetime(df["LOTS End Date Time_CLASSHOT"], utc=True, errors="coerce")
    rows_total = len(df)
    df = df.sort_values(["VISUAL_ID", "_end", "LOTS Seq Key_CLASSHOT"]).drop_duplicates("VISUAL_ID", keep="last")

    hw = pd.read_csv(hw_path, low_memory=False, usecols=["Visual_ID", "Lot", "Lots_Seq_Key", "Unit_Tester_ID"])
    hw = hw.dropna(subset=["Unit_Tester_ID"]).drop_duplicates(["Visual_ID", "Lot", "Lots_Seq_Key"])
    df = df.merge(
        hw.rename(columns={"Visual_ID": "VISUAL_ID", "Lot": "Lot_CLASSHOT", "Lots_Seq_Key": "LOTS Seq Key_CLASSHOT"}),
        on=["VISUAL_ID", "Lot_CLASSHOT", "LOTS Seq Key_CLASSHOT"], how="left",
    )
    if trace_csv:
        t = pd.read_csv(trace_csv, low_memory=False)
        t.columns = [re.sub(r"[^a-z]", "", c.lower()) for c in t.columns]
        t = t.rename(columns={"visualid": "VISUAL_ID", "actuationpan": "Actuation Pan", "cell": "Cell"})
        keep = [c for c in ("VISUAL_ID", "Actuation Pan", "Cell") if c in t.columns]
        df = df.merge(t[keep].drop_duplicates("VISUAL_ID"), on="VISUAL_ID", how="left")
    df["End WW"] = df.get("LOTS End WW_CLASSHOT")
    return df, dom, rows_total


# ----------------------------------------------------------------------- report
def fmt_p(p):
    return "n/a" if p is None or (isinstance(p, float) and np.isnan(p)) else f"{p:.2e}"


def build(vmin_path, hw_path, trace_csv, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    df, dom, rows_total = load(vmin_path, hw_path, trace_csv)
    levels = {k: v for k, v in HW_LEVELS.items() if v in df.columns and df[v].notna().any()}
    missing = [k for k in HW_LEVELS if k not in levels]

    # Domain -> GMM; group identical temperature series
    gmms, groups = {}, {}
    for d, c in dom.items():
        x = pd.to_numeric(df[c["temp"]], errors="coerce")
        df[f"T::{d}"] = x
        df[f"V::{d}"] = pd.to_numeric(df[c["volt"]], errors="coerce")
        df[f"I::{d}"] = pd.to_numeric(df[c["val"]], errors="coerce")
        ok = x.notna()
        g = gmm2(x[ok].values)
        post = pd.Series(np.nan, index=df.index)
        post[ok] = g["post_low"]
        df[f"P::{d}"] = post
        df[f"LOW::{d}"] = np.where(ok, (post > 0.5).astype(float), np.nan)
        gmms[d] = g
        key = tuple(np.round(x.fillna(-999).values, 4))
        groups.setdefault(key, []).append(d)
    group_list = list(groups.values())

    figs_html = []
    sum_rows, assoc_rows = [], []
    for d, g in gmms.items():
        sum_rows.append(dict(
            domain=d, n=g["n"], w_low=g["w"][0], mu_low=g["mu"][0], sd_low=g["sd"][0],
            w_high=g["w"][1], mu_high=g["mu"][1], sd_high=g["sd"][1], valley_cut_C=g["cut"],
            delta_BIC_1_minus_2=g["bic1"] - g["bic2"], n_low=int((df[f"LOW::{d}"] == 1).sum()),
        ))
    gmm_df = pd.DataFrame(sum_rows)

    def fig_html(fig):
        return pio.to_html(fig, full_html=False, include_plotlyjs=False)

    sections = []
    for grp in group_list:
        d0 = grp[0]
        g = gmms[d0]
        x = df[f"T::{d0}"].dropna()
        flag = f"LOW::{d0}"
        low = df[df[flag] == 1]
        high = df[df[flag] == 0]
        h = []
        h.append(f"<h2>{', '.join(grp)}</h2>")
        h.append(
            f"<p>Identical temperature series across: <b>{', '.join(grp)}</b> (sensor-level readings are shared). "
            f"n={g['n']}. GMM: low mode {g['w'][0]*100:.1f}% at {g['mu'][0]:.2f} C (sd {g['sd'][0]:.2f}); "
            f"main mode {g['w'][1]*100:.1f}% at {g['mu'][1]:.2f} C (sd {g['sd'][1]:.2f}); "
            f"valley cut {g['cut']:.2f} C; BIC(1 comp) - BIC(2 comp) = {g['bic1']-g['bic2']:.1f} "
            f"({'2 modes preferred' if g['bic1']-g['bic2']>10 else 'bimodality not supported'}). "
            f"Low-temp units: {len(low)} ({len(low)/g['n']*100:.1f}%).</p>"
        )
        grid = np.linspace(x.min() - 1, x.max() + 1, 400)
        c1, c2 = gmm_curve(g, grid)
        bw = 0.25
        f = go.Figure()
        f.add_histogram(x=x, xbins=dict(size=bw), name="units", marker_color="#8da0cb", opacity=0.8)
        f.add_scatter(x=grid, y=c1 * g["n"] * bw, name="low mode", line=dict(color="#d62728"))
        f.add_scatter(x=grid, y=c2 * g["n"] * bw, name="main mode", line=dict(color="#2ca02c"))
        f.add_scatter(x=grid, y=(c1 + c2) * g["n"] * bw, name="mixture", line=dict(color="black", dash="dash"))
        f.add_vline(x=g["cut"], line_dash="dot", line_color="gray")
        f.update_layout(title=f"{d0} V1 test temperature", xaxis_title="Temperature (C)", yaxis_title="units",
                        height=380, margin=dict(t=50, b=40), template="plotly_white")
        h.append(fig_html(f))

        # temperature vs time
        tt = df.dropna(subset=[f"T::{d0}", "_end"])
        f = px_scatter_time(tt, d0, g["cut"], levels)
        h.append(fig_html(f))

        # hardware association
        h.append("<h3>Hardware association (low-temp mode vs rest)</h3>")
        for lname, col in levels.items():
            res, chi_p, cr = association(df, flag, col)
            if res.empty:
                continue
            for _, r in res.iterrows():
                assoc_rows.append(dict(domain_group="|".join(grp), level=lname, **r.to_dict(), level_chi2_p=chi_p, cramers_v=cr))
            nvals = res["value"].nunique()
            if nvals == 1:
                h.append(f"<p><b>{lname}</b>: single value ({res['value'].iloc[0]}), no variation to test.</p>")
                continue
            h.append(f"<h4>{lname} &mdash; chi-square p={fmt_p(chi_p)}, Cramer's V={'n/a' if cr is None else f'{cr:.2f}'} "
                     f"(values with n&ge;{MIN_N}; {nvals} values)</h4>")
            show = res.head(25) if lname != "Lot" else res
            f = go.Figure(go.Bar(
                x=show["value"], y=show["low_rate"] * 100,
                marker_color=np.where(show["fdr_q"] < 0.05, "#d62728", "#8da0cb"),
                text=[f"{k}/{n}" for k, n in zip(show["n_low"], show["n"])], textposition="outside",
                hovertext=[f"p={p:.2e} q={q:.2e}" for p, q in zip(show["fisher_p"], show["fdr_q"])],
            ))
            f.add_hline(y=len(low) / g["n"] * 100, line_dash="dot", line_color="gray")
            f.update_layout(height=340, margin=dict(t=20, b=90), template="plotly_white",
                            yaxis_title="% low-temp", xaxis_tickangle=-45)
            h.append(fig_html(f))
            sig = res[(res["fdr_q"] < 0.05) & (res["n"] >= MIN_N)]
            if len(sig):
                tbl = sig[["value", "n", "n_low", "low_rate", "fisher_p", "fdr_q"]].copy()
                tbl["low_rate"] = (tbl["low_rate"] * 100).round(1)
                tbl["fisher_p"] = tbl["fisher_p"].map(fmt_p)
                tbl["fdr_q"] = tbl["fdr_q"].map(fmt_p)
                h.append("<p>Significant values (FDR q&lt;0.05; red bars):</p>" + tbl.to_html(index=False, border=0, classes="t"))

        # hardware combination view (Thermal Head x TIU Personality Card) if both available
        if "Thermal Head" in levels and "TIU (Interface Unit Id)" in levels:
            pv = df.dropna(subset=[flag]).pivot_table(
                index=levels["Thermal Head"], columns=levels["TIU (Interface Unit Id)"], values=flag, aggfunc="mean")
            cnt = df.dropna(subset=[flag]).pivot_table(
                index=levels["Thermal Head"], columns=levels["TIU (Interface Unit Id)"], values=flag, aggfunc="size")
            f = go.Figure(go.Heatmap(z=pv.values * 100, x=pv.columns, y=pv.index, colorscale="RdYlGn_r",
                                     zmin=0, zmax=100, colorbar=dict(title="% low"),
                                     customdata=cnt.values, hovertemplate="%{y}<br>%{x}<br>%{z:.0f}% low (n=%{customdata})"))
            f.update_layout(title="Thermal Head x TIU: % low-temp", height=420, template="plotly_white",
                            margin=dict(t=50, b=120), xaxis_tickangle=-45)
            h.append(fig_html(f))
        sections.append("\n".join(h))

    # V1 prints (Voltage / Value) per domain: low vs main mode
    pr = []
    for d in dom:
        flag = f"LOW::{d}"
        lo, hi = df[df[flag] == 1], df[df[flag] == 0]
        row = dict(domain=d, n_low=len(lo), n_main=len(hi))
        for k, lab in (("V", "V1 voltage"), ("I", "SICC value")):
            a, b = lo[f"{k}::{d}"].dropna(), hi[f"{k}::{d}"].dropna()
            row[f"{lab} low median"] = a.median()
            row[f"{lab} main median"] = b.median()
            row[f"{lab} MWU p"] = stats.mannwhitneyu(a, b).pvalue if len(a) > 2 and len(b) > 2 else np.nan
        pr.append(row)
    prints = pd.DataFrame(pr)

    doms = list(dom)
    ncol = 3
    nrow = int(np.ceil(len(doms) / ncol))
    f = make_subplots(rows=nrow, cols=ncol, subplot_titles=doms, vertical_spacing=0.07)
    for i, d in enumerate(doms):
        r, c = divmod(i, ncol)
        for val, col, nm in ((1, "#d62728", "low mode"), (0, "#2ca02c", "main mode")):
            s = df[df[f"LOW::{d}"] == val]
            f.add_scatter(x=s[f"T::{d}"], y=s[f"I::{d}"], mode="markers", marker=dict(size=4, color=col, opacity=0.6),
                          name=nm, showlegend=(i == 0), row=r + 1, col=c + 1)
        f.update_yaxes(type="log", row=r + 1, col=c + 1)
    f.update_layout(height=260 * nrow, template="plotly_white", title="V1 SICC value vs V1 temperature (log y)")
    scatter_html = fig_html(f)

    # outputs
    per_unit_cols = ["VISUAL_ID", "Lot_CLASSHOT", "LOTS Seq Key_CLASSHOT", "LOTS End Date Time_CLASSHOT",
                     "Program Name_CLASSHOT", "FUNCTIONAL_BIN_CLASSHOT"] + list(dict.fromkeys(levels.values()))
    per_unit_cols = [c for c in per_unit_cols if c in df.columns]
    dcols = []
    for d in dom:
        dcols += [f"T::{d}", f"V::{d}", f"I::{d}", f"P::{d}", f"LOW::{d}"]
    out_unit = df[per_unit_cols + dcols].rename(columns={
        **{f"T::{d}": f"{d}_V1_Temperature" for d in dom},
        **{f"V::{d}": f"{d}_V1_Voltage" for d in dom},
        **{f"I::{d}": f"{d}_V1_SICC_Value" for d in dom},
        **{f"P::{d}": f"{d}_P_low_mode" for d in dom},
        **{f"LOW::{d}": f"{d}_low_temp" for d in dom},
    })
    out_unit.to_csv(out_dir / "sicc_v1_temp_per_unit.csv", index=False)
    pd.DataFrame(assoc_rows).to_csv(out_dir / "sicc_v1_temp_hw_association.csv", index=False)
    gmm_df.to_csv(out_dir / "sicc_v1_temp_gmm_summary.csv", index=False)

    css = ("body{font-family:Segoe UI,Arial,sans-serif;margin:24px;max-width:1300px}"
           "table.t{border-collapse:collapse;font-size:12px}table.t td,table.t th{border:1px solid #ccc;padding:3px 8px;text-align:right}"
           "h2{border-top:2px solid #444;padding-top:12px;margin-top:36px}")
    gmm_show = gmm_df.copy()
    for c in gmm_show.columns:
        if gmm_show[c].dtype.kind == "f":
            gmm_show[c] = gmm_show[c].round(3)
    prints_show = prints.copy()
    for c in prints_show.columns:
        if prints_show[c].dtype.kind == "f":
            prints_show[c] = prints_show[c].map(lambda v: "" if pd.isna(v) else (f"{v:.2e}" if "p" == c[-1] else f"{v:.4g}"))
    note_missing = ""
    if missing:
        note_missing = ("<p><b>Not available in this data:</b> " + ", ".join(missing) +
                        (". Actuation Pan / Cell can be added with <code>--trace-hw-csv</code> (TRACE hardware commonality export)."
                         if "Actuation Pan" in missing else ".") + "</p>")
    html = f"""<!doctype html><html><head><meta charset="utf-8"><title>SICC V1 temperature bimodality vs hardware</title>
<style>{css}</style><script>{get_plotlyjs()}</script></head><body>
<h1>NVLAX SICC V1 test temperature: bimodality vs hardware</h1>
<p>Source: {vmin_path.name} ({vmin_path.parent.name}). CLASSHOT rows with temperature: {rows_total}; units analysed (latest CLASSHOT row per unit): {len(df)}.
Hardware is the CLASSHOT session hardware of that row. Low mode = 2-component Gaussian mixture posterior &gt; 0.5 (initialised at ~94 C and ~100 C).</p>
{note_missing}
<h2>Mixture fit per domain</h2>{gmm_show.to_html(index=False, border=0, classes='t')}
<h2>V1 prints: voltage and SICC value, low vs main mode</h2>{prints_show.to_html(index=False, border=0, classes='t')}
{scatter_html}
{''.join(sections)}
</body></html>"""
    out_html = out_dir / "sicc_v1_temp_bimodality_report.html"
    out_html.write_text(html, encoding="utf-8")
    return out_html, gmm_df, pd.DataFrame(assoc_rows), levels, missing


def px_scatter_time(tt, d0, cut, levels):
    color_col = levels.get("Testing Entity (machine)")
    f = go.Figure()
    if color_col:
        for v, g in tt.groupby(color_col):
            f.add_scatter(x=g["_end"], y=g[f"T::{d0}"], mode="markers", name=str(v), marker=dict(size=5, opacity=0.7))
    else:
        f.add_scatter(x=tt["_end"], y=tt[f"T::{d0}"], mode="markers")
    f.add_hline(y=cut, line_dash="dot", line_color="gray")
    f.update_layout(title=f"{d0} V1 temperature vs CLASSHOT end time (by machine)", height=360,
                    template="plotly_white", margin=dict(t=50, b=40), yaxis_title="Temperature (C)")
    return f


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--vmin", type=Path, default=DEFAULT_VMIN)
    ap.add_argument("--hw", type=Path, default=DEFAULT_HW)
    ap.add_argument("--trace-hw-csv", type=Path, default=None,
                    help="CSV with visualId, actuationPan[, cell] from TRACE get_hardware_commonality")
    ap.add_argument("--out-dir", type=Path, default=HERE)
    a = ap.parse_args()
    html, gmm_df, assoc, levels, missing = build(a.vmin, a.hw, a.trace_hw_csv, a.out_dir)
    print(gmm_df.round(3).to_string())
    sig = assoc[(assoc["fdr_q"] < 0.05) & (assoc["n"] >= MIN_N)]
    print("significant (q<0.05, n>=5):", len(sig))
    print(sig.groupby(["domain_group", "level"]).size())
    print("levels:", list(levels), "missing:", missing)
    print(html)
