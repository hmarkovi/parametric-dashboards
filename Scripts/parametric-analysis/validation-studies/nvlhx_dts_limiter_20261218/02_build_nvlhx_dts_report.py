"""NVLHX Classhot Core / Atom DTS at the Vmin-limiter test: is one core (or atom) consistently the hottest?

Inputs
  --raw    AQUA Classhot raw DTS export (TEST_NAME / TEST_RESULT per unit), from 01_select_units_and_config.py's config
  --units  nvlhx_selected_units.csv (units, per-core ILAS Vmin and Setter for Core 5.4 GHz and Atom 4.6 GHz)

Method
  * Each unit is assigned to the limiter test of its limiting core/atom (highest Vmin of the four; the Setter of that
    core names the test). Its DTS string for that same test is used, so the DTS is the temperature record of the
    test that set the Vmin.
  * Per unit: mean DTS over the sensors of each core/atom, deviation from the unit's cross-core mean, hottest and
    coolest core. Ties (DTS is quantized to 0.5 C) share credit equally, so no core is favoured by column order.
  * Equal-chance reference = 1 / number of cores. Bootstrap 95% CI (2000 resamples) for the mean deviation and for
    the hottest share.
  * Limiting core (highest Vmin) is compared with the hottest core.
"""

from __future__ import annotations

import argparse
import html
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

SENSOR = re.compile(r"^([AC]\d+)S(\d+)$")
PALETTE = ["#1261a0", "#008f85", "#bc6c25", "#7952b3", "#aa4565", "#777d23", "#2a9d8f", "#e76f51"]
# group key -> (kind, ILAS prefix, frequency, limiter-instance regex, DTS test-name regex)
GROUPS = {
    "Core 5.4 GHz | ATSPEED ALLCORE": ("Core", "CR", "5.400", r"ATSPEED_CORE_VMIN_K_F5XCRLO_X_CR_F7_5400_ALLCORE$",
                                       r"ATSPEED_CORE_VMIN_K_F5XCRLO_X_CR_F7_5400_ALLCORE_DTS$"),
    "Core 5.4 GHz | SBFT MLC_LS_M0M1": ("Core", "CR", "5.400", r"SBFT_CORE_VMIN_K_F5XCRLO_X_CR_F7_5400_MLC_LS_M0M1$",
                                        r"SBFT_CORE_VMIN_K_F5XCRLO_X_CR_F7_5400_MLC_LS_M0M1_DTS$"),
    "Atom 4.6 GHz | ATSPEED OCC": ("Atom", "AT", "4.600", r"ATSPEED_ATOM_VMIN_K_F5XATLO_X_AT_F7_4600_OCC$",
                                   r"ATSPEED_ATOM_VMIN_K_F5XATLO_X_AT_F7_4600_OCC_DTS$"),
}
N_BOOT = 2000


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def column(frame: pd.DataFrame, *candidates: str) -> str:
    normalized = {re.sub(r"[^a-z0-9]", "", str(c).lower()): c for c in frame.columns}
    for candidate in candidates:
        key = re.sub(r"[^a-z0-9]", "", candidate.lower())
        if key in normalized:
            return normalized[key]
    raise ValueError(f"Missing column; expected {candidates}, found {list(frame.columns)}")


def load_raw(raw_path: Path) -> pd.DataFrame:
    raw = pd.read_csv(raw_path, dtype=str, keep_default_na=False, low_memory=False)
    vid, test = column(raw, "VISUAL_ID"), column(raw, "TEST_NAME")
    value, lot = column(raw, "TEST_RESULT"), column(raw, "LOTFROMFS")
    raw = raw[[vid, lot, test, value]].copy()
    raw.columns = ["unit", "lot", "test", "raw_dts"]
    for key in ("unit", "lot"):
        raw[key] = raw[key].str.strip().str.upper()
    raw["test"] = raw.test.str.strip()
    raw["raw_dts"] = raw.raw_dts.str.strip()
    return raw[raw.raw_dts.ne("")].drop_duplicates()


def units_table(path: Path) -> pd.DataFrame:
    u = pd.read_csv(path, dtype=str, low_memory=False)
    u["unit"], u["lot"] = u.VISUAL_ID.str.strip().str.upper(), u.LOTFROMFS.str.strip().str.upper()
    u["bin"], u["program"] = u.FUNCTIONAL_BIN_CLASSHOT, u["Program Name_CLASSHOT"]
    return u


def parse_dts(raw: pd.DataFrame, test_regex: str, wanted: pd.DataFrame, kind: str) -> pd.DataFrame:
    sel = raw[raw.test.str.contains(test_regex, regex=True)]
    sel = sel.merge(wanted[["unit", "lot"]], on=["unit", "lot"])
    conflicts = sel.groupby(["lot", "unit"]).raw_dts.nunique()
    conflicts = set(conflicts[conflicts.gt(1)].index)
    sel = sel[[(l, u) not in conflicts for l, u in zip(sel.lot, sel.unit)]].drop_duplicates(["lot", "unit"])
    prefix = "C" if kind == "Core" else "A"
    records = []
    for row in sel.itertuples(index=False):
        for token in row.raw_dts.split("|"):
            name, sep, text = token.partition(":")
            m = SENSOR.fullmatch(name.strip())
            if not sep or not m or not m.group(1).startswith(prefix):
                continue
            try:
                number = float(text.strip())
            except ValueError:
                continue
            if np.isfinite(number):
                records.append((row.lot, row.unit, m.group(1), int(m.group(2)), number))
    return pd.DataFrame(records, columns=["lot", "unit", "core", "sensor", "dts"])


def unit_table(long: pd.DataFrame, cores: list[str], meta: pd.DataFrame) -> pd.DataFrame:
    per = long.groupby(["lot", "unit", "core"]).dts.mean().unstack("core").reindex(columns=cores).dropna(subset=cores)
    mean_all = per.mean(axis=1)
    dev = per.sub(mean_all, axis=0)
    dev.columns = [f"{c}_minus_mean" for c in cores]
    out = pd.concat([per, dev], axis=1).reset_index()
    vals = per.to_numpy()
    hot = np.isclose(vals, vals.max(axis=1, keepdims=True), atol=1e-9)
    cold = np.isclose(vals, vals.min(axis=1, keepdims=True), atol=1e-9)
    for i, c in enumerate(cores):
        out[f"{c}_hot_credit"] = (hot[:, i] / hot.sum(axis=1))
        out[f"{c}_cold_credit"] = (cold[:, i] / cold.sum(axis=1))
    out["hottest_core"] = [cores[int(np.argmax(r))] for r in vals]
    out["tied_for_hottest"] = hot.sum(axis=1) > 1
    return out.merge(meta, on=["lot", "unit"], how="left")


def signal(units: pd.DataFrame, cores: list[str], rng: np.random.Generator) -> pd.DataFrame:
    rows, n = [], len(units)
    idx = rng.integers(0, n, size=(N_BOOT, n))
    for c in cores:
        dev, hot, cold = (units[f"{c}_minus_mean"].to_numpy(), units[f"{c}_hot_credit"].to_numpy(),
                          units[f"{c}_cold_credit"].to_numpy())
        bd, bh = dev[idx].mean(axis=1), hot[idx].mean(axis=1)
        rows.append({"core": c, "units": n, "mean_dev_C": dev.mean(), "median_dev_C": float(np.median(dev)),
                     "dev_ci95_low": float(np.percentile(bd, 2.5)), "dev_ci95_high": float(np.percentile(bd, 97.5)),
                     "share_hottest": hot.mean(), "hottest_ci95_low": float(np.percentile(bh, 2.5)),
                     "hottest_ci95_high": float(np.percentile(bh, 97.5)), "share_coolest": cold.mean(),
                     "expected_share_if_equal": 1 / len(cores)})
    return pd.DataFrame(rows)


def limiter_vs_hottest(units: pd.DataFrame, cores: list[str], rng: np.random.Generator) -> pd.DataFrame:
    """Does the limiting core (highest Vmin) run hotter than the others? Credit shared on Vmin ties."""
    vm = units[[f"vmin_{c}" for c in cores]].to_numpy(float)
    lim = np.isclose(vm, np.nanmax(vm, axis=1, keepdims=True), atol=1e-9) & ~np.isnan(vm)
    lim = lim / lim.sum(axis=1, keepdims=True)
    dev = units[[f"{c}_minus_mean" for c in cores]].to_numpy()
    hot = units[[f"{c}_hot_credit" for c in cores]].to_numpy()
    lim_dev = (lim * dev).sum(axis=1)
    lim_is_hot = (lim * hot).sum(axis=1)
    n = len(units)
    idx = rng.integers(0, n, size=(N_BOOT, n))
    return pd.DataFrame([{"units": n, "mean_dev_of_limiting_core_C": lim_dev.mean(),
                          "ci95_low": float(np.percentile(lim_dev[idx].mean(axis=1), 2.5)),
                          "ci95_high": float(np.percentile(lim_dev[idx].mean(axis=1), 97.5)),
                          "share_limiting_core_is_hottest": lim_is_hot.mean(),
                          "hottest_ci95_low": float(np.percentile(lim_is_hot[idx].mean(axis=1), 2.5)),
                          "hottest_ci95_high": float(np.percentile(lim_is_hot[idx].mean(axis=1), 97.5)),
                          "expected_if_unrelated": 1 / len(cores)}])


def limiting_core_share(units: pd.DataFrame, cores: list[str]) -> pd.DataFrame:
    vm = units[[f"vmin_{c}" for c in cores]].to_numpy(float)
    lim = np.isclose(vm, np.nanmax(vm, axis=1, keepdims=True), atol=1e-9) & ~np.isnan(vm)
    lim = lim / lim.sum(axis=1, keepdims=True)
    return pd.DataFrame({"core": cores, "share_limiting_core": lim.mean(axis=0)})


def per_lot(units: pd.DataFrame, cores: list[str], min_units: int = 10) -> pd.DataFrame:
    g = units.groupby("lot")
    t = pd.DataFrame({c: g[f"{c}_minus_mean"].median() for c in cores})
    t["hottest_core_by_median"] = t.idxmax(axis=1)
    for c in cores:
        t[f"{c}_share_hottest"] = g[f"{c}_hot_credit"].mean()
    t["units"] = g.size()
    return t[t.units >= min_units].reset_index()


def sensor_medians(long: pd.DataFrame, cores: list[str]) -> pd.DataFrame:
    sensors = sorted(long.sensor.unique())
    med = long.groupby(["core", "sensor"]).dts.median().unstack("sensor").reindex(index=cores, columns=sensors)
    return med


def fig_dev(units, cores, title):
    fig = go.Figure()
    for c in cores:
        fig.add_trace(go.Box(y=units[f"{c}_minus_mean"], name=c, boxmean=True, boxpoints="outliers"))
    fig.add_hline(y=0, line_dash="dot", line_color="#555")
    fig.update_layout(template="plotly_white", height=480, width=1000, showlegend=False,
                      title=f"{title}: per-unit deviation of each core's mean DTS from the unit's cross-core mean",
                      yaxis_title="°C vs unit mean over all cores")
    return fig


def fig_hot(sig, limshare, title):
    fig = go.Figure()
    fig.add_trace(go.Bar(x=sig.core, y=sig.share_hottest * 100, name="Hottest (tie-shared)",
                         error_y=dict(type="data", symmetric=False,
                                      array=(sig.hottest_ci95_high - sig.share_hottest) * 100,
                                      arrayminus=(sig.share_hottest - sig.hottest_ci95_low) * 100)))
    if limshare is not None:
        fig.add_trace(go.Bar(x=limshare.core, y=limshare.share_limiting_core * 100, name="Limiting core (highest Vmin)"))
    fig.add_hline(y=100 / len(sig), line_dash="dot", line_color="#555",
                  annotation_text=f"equal chance {100 / len(sig):.0f}%")
    fig.update_layout(template="plotly_white", height=440, width=1000, barmode="group",
                      title=f"{title}: share of units where each core is hottest / limiting (error bars: 95% bootstrap CI)",
                      yaxis_title="% of units", legend=dict(orientation="h", y=1.1))
    return fig


def fig_strip(units, cores, title):
    rng = np.random.default_rng(5)
    fig = go.Figure()
    for i, c in enumerate(cores):
        fig.add_trace(go.Scattergl(x=i + rng.uniform(-0.3, 0.3, len(units)), y=units[c], mode="markers", name=c,
                                   marker=dict(size=4, opacity=0.5, color=PALETTE[i % len(PALETTE)]),
                                   customdata=np.column_stack([units.unit, units.lot, units.bin]),
                                   hovertemplate="Unit %{customdata[0]}<br>Lot %{customdata[1]}<br>Bin %{customdata[2]}"
                                                 f"<br>{c} mean DTS %{{y:.2f}} °C<extra></extra>"))
        fig.add_trace(go.Scatter(x=[i], y=[units[c].median()], mode="markers", showlegend=False,
                                 marker=dict(symbol="line-ew", size=26, color="black", line=dict(width=2, color="black"))))
    fig.update_layout(template="plotly_white", height=480, width=1000,
                      title=f"{title}: per-unit mean DTS per core (black bar = median)",
                      xaxis=dict(tickmode="array", tickvals=list(range(len(cores))), ticktext=cores), yaxis_title="°C")
    return fig


def fig_lot(lots, cores, title):
    z = lots[cores].to_numpy()
    lim = float(np.nanmax(np.abs(z))) or 1.0
    fig = go.Figure(go.Heatmap(z=z, x=cores, y=[f"{l} (n={n})" for l, n in zip(lots.lot, lots.units)], colorscale="RdBu_r",
                               zmin=-lim, zmax=lim, colorbar=dict(title="Δ °C"),
                               hovertemplate="%{y} %{x}: %{z:+.2f} °C vs unit mean<extra></extra>"))
    fig.update_yaxes(autorange="reversed")
    fig.update_layout(template="plotly_white", height=140 + 28 * len(lots), width=1000,
                      title=f"{title}: median per-core deviation by lot (lots with ≥10 units)")
    return fig


def fig_sensor(med, title):
    dev = med - med.mean(axis=0)
    lim = float(np.nanmax(np.abs(dev.to_numpy()))) or 1.0
    fig = go.Figure(go.Heatmap(z=dev.to_numpy(), x=[f"S{s}" for s in med.columns], y=list(med.index), colorscale="RdBu_r",
                               zmin=-lim, zmax=lim, colorbar=dict(title="Δ °C"),
                               hovertemplate="%{y}%{x}: %{z:+.2f} °C vs sensor median across cores<extra></extra>"))
    fig.update_yaxes(autorange="reversed")
    fig.update_layout(template="plotly_white", height=380, width=1300,
                      title=f"{title}: median DTS per core and sensor relative to the cross-core mean of that sensor")
    return fig


def analyse_group(name, spec, units, raw, out, rng):
    kind, prefix, freq, lim_regex, test_regex = spec
    key = slug(name)
    n_c = 4
    cols = {n: {k: f"ILAS_{prefix}{n}_F7_Flow1_Freq{freq}_C{n}_{k}" for k in ("Vmin", "Setter")} for n in range(n_c)}
    u = units[units.core_complete if kind == "Core" else units.atom_complete].copy()
    vm = np.column_stack([pd.to_numeric(u[cols[n]["Vmin"]], errors="coerce") for n in range(n_c)])
    lim_core = np.nanargmax(vm, axis=1)
    lim_setter = np.array([str(u.iloc[i][cols[int(lim_core[i])]["Setter"]]).split("::")[-1] for i in range(len(u))])
    u["limiter_instance"] = lim_setter
    sel = u[[bool(re.search(lim_regex, s)) for s in lim_setter]].copy()
    prefix_c = "C" if kind == "Core" else "A"
    for n in range(n_c):
        sel[f"vmin_{prefix_c}{n}"] = pd.to_numeric(sel[cols[n]["Vmin"]], errors="coerce")
    long = parse_dts(raw, test_regex, sel[["unit", "lot"]], kind)
    info = {"group": name, "units_in_group": len(sel), "units_with_dts_string": long.groupby(["lot", "unit"]).ngroups}
    if long.empty:
        return info, None
    counts = long.groupby("core").unit.nunique()
    cores = sorted(counts[counts >= 0.9 * long.unit.nunique()].index, key=lambda c: int(c[1:]))
    meta = sel[["lot", "unit", "bin", "program", "limiter_instance"] + [f"vmin_{prefix_c}{n}" for n in range(n_c)]]
    ut = unit_table(long[long.core.isin(cores)], cores, meta)
    aligned = all(f"vmin_{c}" in ut.columns for c in cores)  # Atom: A0..A3 in DTS and AT0..AT3 in ILAS
    info.update({"cores": ",".join(cores), "units_analysed": len(ut), "tied_for_hottest": int(ut.tied_for_hottest.sum())})
    if len(ut) < 20:
        return info, None
    sig = signal(ut, cores, rng)
    lim = limiter_vs_hottest(ut, cores, rng) if aligned else None
    limshare = limiting_core_share(ut, cores) if aligned else None
    lots = per_lot(ut, cores)
    med = sensor_medians(long[long.core.isin(cores) & long.unit.isin(ut.unit)], cores)
    ut.to_csv(out / f"{key}_unit_table.csv", index=False)
    sig.to_csv(out / f"{key}_hotter_signal.csv", index=False)
    if aligned:
        lim.to_csv(out / f"{key}_limiting_core_vs_hottest.csv", index=False)
    lots.to_csv(out / f"{key}_by_lot.csv", index=False)
    return info, dict(name=name, cores=cores, units=ut, sig=sig, lim=lim, limshare=limshare, lots=lots, med=med,
                      long=long)


def conclusion(res) -> str:
    sig = res["sig"]
    top = sig.sort_values("share_hottest", ascending=False).iloc[0]
    exp = 1 / len(sig)
    sep = top.hottest_ci95_low > exp
    verdict = ("hottest more often than chance (CI above the equal-chance level)" if sep else
               "within chance of the equal-chance level")
    text = (f"{top.core} is hottest in {top.share_hottest:.1%} of units (95% CI {top.hottest_ci95_low:.1%} to "
            f"{top.hottest_ci95_high:.1%}; equal chance {exp:.1%}) — {verdict}. Mean deviation of {top.core} from the "
            f"unit mean: {top.mean_dev_C:+.2f} °C (CI {top.dev_ci95_low:+.2f} to {top.dev_ci95_high:+.2f}). ")
    if res["lim"] is None:
        return text + ("The DTS string has 8 cores (C0–C7) while the ILAS Vmin columns have 4 (CR0–CR3); their mapping is "
                       "not documented, so the limiting core is not compared with the hottest core.")
    l = res["lim"].iloc[0]
    return text + (f"The limiting core (highest Vmin) is the hottest in {l.share_limiting_core_is_hottest:.1%} of units "
            f"(CI {l.hottest_ci95_low:.1%} to {l.hottest_ci95_high:.1%}; unrelated would be {l.expected_if_unrelated:.0%}); "
            f"its mean deviation is {l.mean_dev_of_limiting_core_C:+.2f} °C.")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True, type=Path)
    ap.add_argument("--units", required=True, type=Path)
    ap.add_argument("--output", required=True, type=Path)
    a = ap.parse_args()
    a.output.mkdir(parents=True, exist_ok=True)
    units = units_table(a.units)
    units["core_complete"] = units.core_complete.astype(str).str.lower().eq("true")
    units["atom_complete"] = units.atom_complete.astype(str).str.lower().eq("true")
    raw = load_raw(a.raw)
    raw = raw[raw.unit.isin(set(units.unit))]
    rng = np.random.default_rng(11)
    infos, results = [], []
    for name, spec in GROUPS.items():
        info, res = analyse_group(name, spec, units, raw, a.output, rng)
        infos.append(info)
        if res:
            results.append(res)
            print(name, info)
            print(res["sig"].round(3).to_string(index=False))
            if res["lim"] is not None:
                print(res["lim"].round(3).to_string(index=False))
        else:
            print(name, info, "-> not analysed")
    cov = pd.DataFrame(infos)
    cov.to_csv(a.output / "nvlhx_group_coverage.csv", index=False)
    tests_found = raw.test.value_counts().rename_axis("test").reset_index(name="rows")
    tests_found.to_csv(a.output / "nvlhx_dts_tests_in_raw.csv", index=False)

    body = ("<style>body{font-family:Segoe UI,Arial;margin:24px;color:#19283b}table{border-collapse:collapse;font-size:13px}"
            "th,td{border:1px solid #d5deea;padding:5px 9px}th{background:#e8f0fa}h1{color:#102a43}"
            ".callout{border-left:6px solid #1261a0;background:#eef5fc;padding:12px;font-weight:600}"
            "nav a{margin-right:14px}</style>"
            "<h1>NVLHX Classhot Core and Atom DTS at the Vmin limiter</h1>"
            "<p>Question: when one Core or Atom limits Vmin, is a specific Core/Atom consistently the hottest, "
            "as seen in the NVLAX analysis?</p>"
            "<p>Population: 1000 units from the cross-product HX file (NVLHX66C0H13K00S647), 22 Classhot lots; selection "
            "rule in <code>nvlhx_selected_units.csv</code>. Each unit is placed in the group of the limiter test of its "
            "limiting core/atom (highest Vmin of the four, F7 5.4 GHz Core / 4.6 GHz Atom), and its DTS string for that "
            "test is used. DTS is the mean over the sensors of each core; ties share credit. "
            "Equal chance = 1 / number of cores (Core: 8 DTS cores, 12.5%; Atom: 4 atoms, 25%).</p><nav>")
    for r in results:
        body += f"<a href='#{slug(r['name'])}'>{html.escape(r['name'])}</a>"
    body += "<a href='#coverage'>Coverage</a></nav>"
    first = True
    for r in results:
        t = r["name"]
        body += (f"<h2 id='{slug(t)}'>{html.escape(t)} — {len(r['units'])} units</h2>"
                 f"<p class='callout'>{html.escape(conclusion(r))}</p>"
                 + "<h3>Hotter-core signal</h3>" + r["sig"].to_html(index=False, float_format=lambda x: f"{x:.3f}")
                 + ("<h3>Limiting core versus hottest core</h3>" + r["lim"].to_html(index=False, float_format=lambda x: f"{x:.3f}")
                    if r["lim"] is not None else "")
                 + fig_hot(r["sig"], r["limshare"], t).to_html(full_html=False, include_plotlyjs=first)
                 + fig_dev(r["units"], r["cores"], t).to_html(full_html=False, include_plotlyjs=False)
                 + fig_strip(r["units"], r["cores"], t).to_html(full_html=False, include_plotlyjs=False)
                 + fig_lot(r["lots"], r["cores"], t).to_html(full_html=False, include_plotlyjs=False)
                 + "<h3>Median per-core deviation and hottest share by lot</h3>"
                 + r["lots"].to_html(index=False, float_format=lambda x: f"{x:.2f}")
                 + fig_sensor(r["med"], t).to_html(full_html=False, include_plotlyjs=False))
        first = False
    body += ("<h2 id='coverage'>Coverage</h2>" + cov.to_html(index=False)
             + "<h3>DTS tests found in the raw export</h3>" + tests_found.to_html(index=False)
             + "<p>Not analysed: units whose limiting core's limiter is another test (small groups), units without a DTS "
               "string for their limiter test, and units missing any core in the DTS string. Per-sensor positions are "
               "compared through the heatmap; the main statistic is the per-core mean over sensors.</p>")
    (a.output / "nvlhx_core_atom_dts_limiter_report.html").write_text(
        f"<!doctype html><html><head><meta charset='utf-8'></head><body>{body}</body></html>", encoding="utf-8")
    print("Output:", a.output)


if __name__ == "__main__":
    main()
