"""Out-of-sample validation of 25M00 SICC V1 low-temperature modes on 25M10.

The M00 GMM parameters are applied unchanged to M10. M10 is refitted only for display.
"""
from pathlib import Path
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs
from scipy import stats

import build_sicc_v1_temp_bimodality as b

OUT = Path(__file__).resolve().parent
M00 = b.DATA_ROOT / "M00S648" / "Vmin_20261221.csv"
M10 = b.DATA_ROOT / "M10S649" / "Vmin_20261221.csv"
HW = b.DEFAULT_HW
MIN_N = 10

SERIES = (
    ("SA", lambda d: d.startswith("SA")),
    ("GT", lambda d: d == "GT"),
    ("IA/AT/CCF", lambda d: d.startswith("IA") or d.startswith("AT") or d == "CCF"),
)


def posterior_low(x, g):
    x = np.asarray(x, dtype=float)
    p = np.asarray([g["w"][k] * stats.norm.pdf(x, g["mu"][k], g["sd"][k]) for k in range(2)])
    return p[0] / (p.sum(axis=0) + 1e-300)


def rates(df, flag, col):
    x = df[[col, flag]].dropna().copy()
    x[col] = x[col].astype(str)
    return x.groupby(col)[flag].agg(n="size", k="sum")


def chi2_p(tab):
    tab = np.asarray(tab, dtype=float)
    if tab.size == 0 or tab.shape[1] != 2:
        return np.nan
    if tab.sum(axis=1).min() <= 0:
        return np.nan
    if tab[:, 0].sum() <= 0 or tab[:, 1].sum() <= 0:
        return np.nan
    try:
        return float(stats.chi2_contingency(tab)[1])
    except ValueError:
        return np.nan


def main():
    d0, dom0, rows0 = b.load(M00, HW, None)
    d1, dom1, rows1 = b.load(M10, HW, None)
    levels0 = {k: v for k, v in b.HW_LEVELS.items() if v in d0.columns and d0[v].notna().any()}
    levels1 = {k: v for k, v in b.HW_LEVELS.items() if v in d1.columns and d1[v].notna().any()}

    series_summary = []
    replication = []
    per_unit = pd.DataFrame({"VISUAL_ID": d1["VISUAL_ID"]})

    for series_name, pred in SERIES:
        dnames0 = [d for d in dom0 if pred(d)]
        dnames1 = [d for d in dom1 if pred(d)]
        if not dnames0 or not dnames1:
            continue
        dname0 = dnames0[0]
        dname1 = dnames1[0]
        col0 = dom0[dname0]["temp"]
        col1 = dom1[dname1]["temp"]
        x0 = pd.to_numeric(d0[col0], errors="coerce")
        x1 = pd.to_numeric(d1[col1], errors="coerce")

        g0 = b.gmm2(x0.dropna().values)
        g1 = b.gmm2(x1.dropna().values)
        p0 = np.full(len(d0), np.nan)
        p1 = np.full(len(d1), np.nan)
        ok0 = x0.notna().values
        ok1 = x1.notna().values
        p0[ok0] = posterior_low(x0[ok0].values, g0)
        p1[ok1] = posterior_low(x1[ok1].values, g0)
        low0 = (p0 > 0.5).astype(float)
        low1 = (p1 > 0.5).astype(float)
        low0[~ok0] = np.nan
        low1[~ok1] = np.nan

        d0["_low_tmp"] = low0
        d1["_low_tmp"] = low1

        n0 = np.isfinite(p0).sum()
        n1 = np.isfinite(p1).sum()
        series_summary.append(dict(
            series=series_name,
            M00_units=n0,
            M00_low_fraction=np.nanmean(low0),
            M00_mu_low=g0["mu"][0], M00_mu_main=g0["mu"][1],
            M00_sd_low=g0["sd"][0], M00_sd_main=g0["sd"][1],
            M00_valley_cut=g0["cut"], M00_delta_BIC=g0["bic1"] - g0["bic2"],
            M10_units=n1,
            M10_low_fraction_fixed_M00=np.nanmean(low1),
            M10_mu_low=g1["mu"][0], M10_mu_main=g1["mu"][1],
            M10_delta_BIC=g1["bic1"] - g1["bic2"],
        ))

        per_unit[f"{series_name}_V1_Temperature"] = x1.values
        per_unit[f"{series_name}_P_low_fixed_M00"] = p1
        per_unit[f"{series_name}_low_fixed_M00"] = low1

        for level in ("Testing Entity (machine)", "HDMT Tester ID", "TIU (Interface Unit Id)",
                      "TIU Personality Card", "Thermal Head", "Socket", "Class Handler", "Lot", "End WW"):
            if level not in levels0 or level not in levels1:
                continue
            col0 = levels0[level]
            col1 = levels1[level]
            r0 = rates(d0, "_low_tmp", col0)
            r1 = rates(d1, "_low_tmp", col1)
            j = r0.join(r1, lsuffix="_M00", rsuffix="_M10", how="outer").fillna(0)
            j["rate_M00"] = j["k_M00"] / j["n_M00"]
            j["rate_M10"] = j["k_M10"] / j["n_M10"]
            shared = j[(j["n_M00"] >= MIN_N) & (j["n_M10"] >= MIN_N)].copy()

            rho = p_rho = np.nan
            top_values = []
            top_fisher_p = top_fisher_or = np.nan
            if len(shared) >= 4:
                rho, p_rho = stats.spearmanr(shared["rate_M00"], shared["rate_M10"])
                cut = shared["rate_M00"].quantile(0.75)
                top_values = shared.index[shared["rate_M00"] >= cut].tolist()
                top = shared.loc[top_values]
                rest = shared.drop(index=top_values)
                top_tab = [[int(top["k_M10"].sum()), int(top["n_M10"].sum() - top["k_M10"].sum())],
                           [int(rest["k_M10"].sum()), int(rest["n_M10"].sum() - rest["k_M10"].sum())]]
                top_fisher_or, top_fisher_p = stats.fisher_exact(top_tab, alternative="greater")

            m10_big = j[j["n_M10"] >= MIN_N]
            m10_chi_p = chi2_p(np.array([m10_big["k_M10"].values,
                                         (m10_big["n_M10"] - m10_big["k_M10"]).values]).T)

            pool = pd.concat([
                d0[[col0, "_low_tmp"]].rename(columns={col0: "value", "_low_tmp": "low"}),
                d1[[col1, "_low_tmp"]].rename(columns={col1: "value", "_low_tmp": "low"}),
            ], ignore_index=True)
            pr = pool.dropna().copy()
            pr["value"] = pr["value"].astype(str)
            pr = pr.groupby("value")["low"].agg(n="size", k="sum")
            pr = pr[pr["n"] >= MIN_N]
            pooled_chi_p = chi2_p(np.array([pr["k"].values, (pr["n"] - pr["k"]).values]).T)

            replication.append(dict(
                series=series_name, level=level, shared_values=len(shared),
                spearman_rho=rho, spearman_p=p_rho,
                M00_top_quartile_values="|".join(map(str, top_values)),
                top_quartile_M10_Fisher_p=top_fisher_p,
                top_quartile_M10_Fisher_OR=top_fisher_or,
                M10_chi2_p=m10_chi_p,
                pooled_M00_M10_chi2_p=pooled_chi_p,
            ))

    ss = pd.DataFrame(series_summary)
    rr = pd.DataFrame(replication)
    ss.to_csv(OUT / "validation_25M10_series_summary.csv", index=False)
    rr.to_csv(OUT / "validation_25M10_hw_replication.csv", index=False)

    for level in ["Testing Entity (machine)", "HDMT Tester ID", "Thermal Head", "TIU (Interface Unit Id)", "TIU Personality Card"]:
        if level not in levels0 or level not in levels1:
            continue

    extra_hw = [c for c in [levels1.get("Testing Entity (machine)"), levels1.get("Lot"), levels1.get("End WW")]
                if c in d1.columns]
    if extra_hw:
        per_unit = per_unit.merge(d1[["VISUAL_ID"] + list(dict.fromkeys(extra_hw))].drop_duplicates("VISUAL_ID"),
                                  on="VISUAL_ID", how="left")
    for level in ("HDMT Tester ID", "TIU (Interface Unit Id)", "TIU Personality Card", "Thermal Head"):
        col = levels1.get(level)
        if col:
            per_unit = per_unit.merge(d1[["VISUAL_ID", col]].drop_duplicates("VISUAL_ID"),
                                      on="VISUAL_ID", how="left")
    per_unit.to_csv(OUT / "validation_25M10_per_unit.csv", index=False)

    html_parts = []
    for srow in series_summary:
        html_parts.append("<h2>{series}</h2><table><tr><td>M00 units</td><td>{M00_units}</td></tr><tr><td>M00 low fraction</td><td>{M00_low_fraction:.1%}</td></tr><tr><td>M00 modes C</td><td>{M00_mu_low:.2f} / {M00_mu_main:.2f}</td></tr><tr><td>M10 units</td><td>{M10_units}</td></tr><tr><td>M10 low fraction fixed M00 params</td><td>{M10_low_fraction_fixed_M00:.1%}</td></tr><tr><td>M10 refit modes C</td><td>{M10_mu_low:.2f} / {M10_mu_main:.2f}</td></tr></table>".format(**srow))

    fig_html = []
    for level in ("HDMT Tester ID", "Thermal Head", "TIU Personality Card"):
        sub = rr[(rr["level"] == level) & rr["series"].notna()]
        if sub.empty:
            continue
        fig = go.Figure(go.Bar(x=sub["series"], y=-np.log10(sub["M10_chi2_p"].clip(lower=1e-12)),
                               text=sub["M10_chi2_p"].map(lambda p: f"p={p:.3g}"), textposition="outside"))
        fig.update_layout(title=f"M10 hardware heterogeneity: {level}", yaxis_title="-log10(M10 chi-square p)",
                          template="plotly_white", height=360)
        fig_html.append(fig.to_html(full_html=False, include_plotlyjs=False))

    css = "body{font-family:Segoe UI,Arial,sans-serif;margin:24px;max-width:1200px}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 8px;text-align:right}"
    html = ("<!doctype html><html><head><meta charset='utf-8'><title>SICC 25M10 validation</title>"
            f"<style>{css}</style><script>{get_plotlyjs()}</script></head><body>"
            "<h1>SICC V1 temperature: 25M10 validation</h1>"
            f"<p>M00 source units: {len(d0)}; M10 source units: {len(d1)}. M00 and M10 program rows: "
            f"{d0['Program Name_CLASSHOT'].value_counts(dropna=False).to_dict()} / "
            f"{d1['Program Name_CLASSHOT'].value_counts(dropna=False).to_dict()}.</p>"
            "<p>The M00 mixture parameters are frozen and applied to M10. M10 is refitted only for comparison.</p>" )
    html += "".join(html_parts)
    html += "<h2>Hardware replication</h2>"
    html += rr.to_html(index=False, border=1, classes="t", float_format=lambda v: f"{v:.4g}")
    html += "".join(fig_html) + "</body></html>"
    report = OUT / "validation_25M10_report.html"
    report.write_text(html, encoding="utf-8")

    print("M00 units:", len(d0), "M10 units:", len(d1))
    print(ss.round(4).to_string(index=False))
    print(rr.round(4).to_string(index=False))
    print(report)


if __name__ == "__main__":
    main()
