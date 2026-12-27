"""Core per-sensor DTS comparison for the 5.4 GHz Vmin-limiter test (Classhot units).

Separate from the Atom analysis (sort_lot_classhot_20261215/build_atom_dts_report.py), which is not modified.
Goal: signal whether a specific Core (C0..Cn) runs hotter than the others on the same unit.
"""

from __future__ import annotations

import argparse
import html
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

SENSOR = re.compile(r"^(C\d+)S(\d+)$")
PALETTE = ["#1261a0", "#008f85", "#bc6c25", "#7952b3", "#aa4565", "#777d23",
           "#2a9d8f", "#e76f51", "#264653", "#8d6b94", "#6a994e", "#bb3e03"]


def column(frame: pd.DataFrame, *candidates: str) -> str:
    normalized = {re.sub(r"[^a-z0-9]", "", str(c).lower()): c for c in frame.columns}
    for candidate in candidates:
        key = re.sub(r"[^a-z0-9]", "", candidate.lower())
        if key in normalized:
            return normalized[key]
    raise ValueError(f"Missing column; expected {candidates}, found {list(frame.columns)}")


LOTS = ["P6492250", "P6492260", "P6500960RR", "P6500970RR", "P6500980RR", "P6500990RR",
        "P6501670", "P6501680", "P6501690", "P6501700", "P6502100", "P6502110"]


def load_mapping(tracking_path: Path) -> pd.DataFrame:
    trk = pd.read_csv(tracking_path, dtype=str, keep_default_na=False, low_memory=False)
    # The tracking export also contains unrelated lots; keep the requested ones and the latest record
    # within the 6248 CLASSHOT subflow (Operation_Final_Latest_Flag would drop units whose final record is elsewhere).
    trk = trk[trk.Operation.eq("6248") & trk.SubFlowStep.str.upper().eq("CLASSHOT")
              & trk.Oper_SubFlowStep_Latest_Flag.eq("Y") & trk.Lot.isin(LOTS)].copy()
    for key in ["Lot", "Visual_ID"]:
        trk[key] = trk[key].str.strip().str.upper()
    keep = ["Lot", "Visual_ID", "Functional_Bin", "Interface_Bin", "Test_Program_Name",
            "LOTS_End_Date_Time", "Facility"]
    trk = trk[[c for c in keep if c in trk.columns]]
    trk = trk.drop_duplicates()
    if trk.duplicated(["Lot", "Visual_ID"]).any():
        raise ValueError("Tracking has conflicting latest rows for the same lot/visual ID")
    return trk.reset_index(drop=True)


def load_data(raw_path: Path, mapping: pd.DataFrame, test_regex: str) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    raw = pd.read_csv(raw_path, dtype=str, keep_default_na=False, low_memory=False)
    vid = column(raw, "VISUAL_ID", "Visual ID", "VisualId")
    test = column(raw, "TEST_NAME", "TestName", "Test Name")
    value = column(raw, "TEST_RESULT", "Value", "Test Result")
    lot = column(raw, "LOTFROMFS", "LotFromFs", "LOT", "Lot")
    names = raw[test].str.strip()
    selected = names[names.str.contains(test_regex, regex=True)].unique()
    if len(selected) != 1:
        raise ValueError(f"Expected exactly one test matching {test_regex!r}, found {list(selected)}")
    test_name = selected[0]
    raw = raw.loc[names.eq(test_name), [vid, lot, value]].copy()
    raw.columns = ["Visual_ID", "Lot", "raw_dts"]
    for key in ["Visual_ID", "Lot"]:
        raw[key] = raw[key].str.strip().str.upper()
    raw["raw_dts"] = raw["raw_dts"].str.strip()
    raw = raw.loc[raw.raw_dts.ne("")].drop_duplicates()
    conflicts = raw.groupby(["Lot", "Visual_ID"]).raw_dts.nunique()
    conflicts = conflicts[conflicts.gt(1)].index
    raw = raw.set_index(["Lot", "Visual_ID"])
    raw = raw.loc[~raw.index.isin(conflicts)].reset_index().drop_duplicates(["Lot", "Visual_ID"])
    coverage = mapping.merge(raw, on=["Lot", "Visual_ID"], how="left", validate="one_to_one")
    coverage["DTS_status"] = np.where(coverage.raw_dts.notna(), "available", "missing or blank")
    amb = pd.MultiIndex.from_frame(coverage[["Lot", "Visual_ID"]]).isin(conflicts)
    coverage.loc[amb, "DTS_status"] = "ambiguous retests"
    records = []
    for row in coverage.itertuples(index=False):
        if row.DTS_status != "available":
            continue
        for token in row.raw_dts.split("|"):
            name, sep, text = token.partition(":")
            m = SENSOR.fullmatch(name.strip())
            if not sep or not m:
                continue
            try:
                number = float(text.strip())
            except ValueError:
                continue
            if np.isfinite(number):
                records.append((row.Lot, row.Visual_ID, row.Functional_Bin, row.Test_Program_Name,
                                m.group(1), int(m.group(2)), number))
    long = pd.DataFrame(records, columns=["lot", "unit", "bin", "program", "core", "sensor", "dts"])
    parsed = set(zip(long.lot, long.unit))
    bad = coverage.apply(lambda r: r.DTS_status == "available" and (r.Lot, r.Visual_ID) not in parsed, axis=1)
    coverage.loc[bad, "DTS_status"] = "no parseable C sensors"
    return coverage, long, test_name


def core_order(long: pd.DataFrame) -> list[str]:
    return sorted(long.core.unique(), key=lambda c: int(c[1:]))


def unit_core_table(long: pd.DataFrame, cores: list[str]) -> pd.DataFrame:
    """One row per unit: mean DTS over the sensors of each core, plus cross-core deviation."""
    per = long.groupby(["lot", "unit", "bin", "program", "core"]).dts.mean().unstack("core")
    per = per.reindex(columns=cores).dropna(subset=cores)  # only units where every core is present
    mean_all = per[cores].mean(axis=1)
    dev = per[cores].sub(mean_all, axis=0)
    dev.columns = [f"{c}_minus_mean" for c in cores]
    out = pd.concat([per, dev], axis=1)
    out["hottest_core"] = per[cores].idxmax(axis=1)
    out["coolest_core"] = per[cores].idxmin(axis=1)
    return out.reset_index()


def core_signal(units: pd.DataFrame, cores: list[str]) -> pd.DataFrame:
    rows = []
    n = len(units)
    rng = np.random.default_rng(11)
    for c in cores:
        dev = units[f"{c}_minus_mean"].to_numpy()
        boots = [rng.choice(dev, size=len(dev), replace=True).mean() for _ in range(2000)]
        rows.append({"core": c, "units": n, "mean_dev_from_unit_mean_C": dev.mean(),
                     "median_dev_C": float(np.median(dev)),
                     "ci95_low": float(np.percentile(boots, 2.5)), "ci95_high": float(np.percentile(boots, 97.5)),
                     "units_hottest": int(units.hottest_core.eq(c).sum()),
                     "share_hottest": float(units.hottest_core.eq(c).mean()),
                     "units_coolest": int(units.coolest_core.eq(c).sum()),
                     "share_coolest": float(units.coolest_core.eq(c).mean())})
    out = pd.DataFrame(rows)
    out["expected_share_if_equal"] = 1 / len(cores)
    return out


def per_lot_signal(units: pd.DataFrame, cores: list[str]) -> pd.DataFrame:
    dev_cols = [f"{c}_minus_mean" for c in cores]
    table = units.groupby("lot")[dev_cols].median()
    table.columns = cores
    table["hottest_core_by_median"] = table.idxmax(axis=1)
    table["units"] = units.groupby("lot").size()
    return table.reset_index()


def sensor_summary(long: pd.DataFrame, cores: list[str]) -> pd.DataFrame:
    results = []
    for (lot, sensor), rows in long.groupby(["lot", "sensor"], sort=True):
        stats = rows.groupby("core").dts.agg(["median", "mean"]).sort_values(["median", "mean"], ascending=False)
        pivot = rows.pivot_table(index="unit", columns="core", values="dts", aggfunc="mean")
        best = stats.index[0]
        results.append({"lot": lot, "sensor": sensor, "highest_core": best, "median": stats.iloc[0]["median"],
                        "runner_up": stats.index[1] if len(stats) > 1 else "",
                        "median_gap": stats.iloc[0]["median"] - stats.iloc[1]["median"] if len(stats) > 1 else np.nan,
                        "units_where_tied_or_highest": int(pivot[best].eq(pivot.max(axis=1)).sum()),
                        "units_with_sensor": len(pivot)})
    return pd.DataFrame(results)


def sensor_figure(long: pd.DataFrame, cores: list[str], burnt_points: pd.DataFrame | None = None,
                  burnt_label: str = "") -> go.Figure:
    sensors = sorted(long.sensor.unique())
    ncols = 4
    nrows = int(np.ceil(len(sensors) / ncols))
    fig = make_subplots(rows=nrows, cols=ncols, subplot_titles=[f"S{s}" for s in sensors],
                        horizontal_spacing=0.035, vertical_spacing=min(0.06, 0.3 / nrows), shared_yaxes=True)
    rng = np.random.default_rng(7)
    lots = sorted(long.lot.unique())
    pos = {c: i for i, c in enumerate(cores)}
    seen: set[str] = set()
    for idx, sensor in enumerate(sensors):
        row, col = divmod(idx, ncols)
        for li, lot in enumerate(lots):
            data = long[(long.sensor == sensor) & (long.lot == lot)]
            for highlighted in (False, True):
                d = data[(data["bin"] == "1902") == highlighted]
                if d.empty:
                    continue
                x = d.core.map(pos).to_numpy(float) + rng.uniform(-0.3, 0.3, len(d))
                label = f"{lot} — bin 1902" if highlighted else f"{lot} — other bins"
                fig.add_trace(go.Scattergl(
                    x=x, y=d.dts, mode="markers", name=label, legendgroup=label, showlegend=label not in seen,
                    marker=dict(size=12 if highlighted else 4, color="#ef1263" if highlighted else PALETTE[li % len(PALETTE)],
                                opacity=1 if highlighted else 0.45, symbol="diamond" if highlighted else "circle",
                                line=dict(color="#121212", width=1.5 if highlighted else 0)),
                    customdata=np.column_stack([d.unit, d.core, d["bin"], d.program, d.lot]),
                    hovertemplate="Lot %{customdata[4]}<br>Unit %{customdata[0]}<br>Core %{customdata[1]}"
                                  "<br>Functional bin %{customdata[2]}<br>Program %{customdata[3]}"
                                  f"<br>Sensor S{sensor}<br>DTS %{{y:.2f}} °C<extra></extra>"),
                    row=row + 1, col=col + 1)
                seen.add(label)
        medians = long[long.sensor == sensor].groupby("core").dts.median()
        fig.add_trace(go.Scatter(x=[pos[c] for c in medians.index], y=medians.values, mode="markers",
                                 marker=dict(symbol="line-ew", size=15, color="black", line=dict(width=2, color="black")),
                                 name="All-lot median", legendgroup="median", showlegend=(idx == 0)),
                      row=row + 1, col=col + 1)
        fig.update_xaxes(tickmode="array", tickvals=list(range(len(cores))), ticktext=cores,
                         tickangle=-90, tickfont=dict(size=9), row=row + 1, col=col + 1)
    if burnt_points is not None:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "burnt_units_classhot_20261217"))
        import burnt_units_overlay as burnt
        burnt.add_overlay(fig, burnt_points, [int(s) for s in sensors], cores, ncols, burnt_label)
    fig.update_layout(height=315 * nrows + 140, width=1750, template="plotly_white",
                      title="Classhot Core DTS (5.4 GHz limiter test) by sensor and core — bin 1902 highlighted",
                      legend=dict(orientation="h", y=1.04), margin=dict(t=150, b=50))
    return fig


def deviation_figure(units: pd.DataFrame, cores: list[str]) -> go.Figure:
    fig = go.Figure()
    for c in cores:
        fig.add_trace(go.Box(y=units[f"{c}_minus_mean"], name=c, boxmean=True, boxpoints="outliers"))
    fig.add_hline(y=0, line_dash="dot", line_color="#555")
    fig.update_layout(template="plotly_white", height=520, width=1100, showlegend=False,
                      title="Per-unit deviation of each core's mean DTS from the unit's cross-core mean",
                      yaxis_title="°C vs unit mean over all cores")
    return fig


def hottest_figure(signal: pd.DataFrame) -> go.Figure:
    fig = go.Figure(go.Bar(x=signal.core, y=signal.share_hottest * 100, name="Hottest core"))
    fig.add_hline(y=100 / len(signal), line_dash="dot", line_color="#555")
    fig.update_layout(template="plotly_white", height=420, width=1100, showlegend=False,
                      title="Share of units where each core is the hottest (dotted = equal chance)",
                      yaxis_title="% of units")
    return fig


def heatmap_figure(long: pd.DataFrame, cores: list[str]) -> go.Figure:
    sensors = sorted(long.sensor.unique())
    med = long.groupby(["core", "sensor"]).dts.median().unstack("sensor").reindex(index=cores, columns=sensors)
    dev = med - med.mean(axis=0)
    limit = float(np.nanmax(np.abs(dev.to_numpy()))) or 1.0
    fig = go.Figure(go.Heatmap(z=dev.to_numpy(), x=[f"S{s}" for s in sensors], y=cores, colorscale="RdBu_r",
                               zmin=-limit, zmax=limit, colorbar=dict(title="Δ °C"),
                               hovertemplate="%{y}%{x}: %{z:.2f} °C vs sensor median across cores<extra></extra>"))
    fig.update_yaxes(autorange="reversed")
    fig.update_layout(template="plotly_white", height=420, width=1750,
                      title="Median DTS per core and sensor, relative to the mean across cores for that sensor")
    return fig


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True, type=Path)
    ap.add_argument("--tracking", required=True, type=Path)
    ap.add_argument("--test-regex", required=True)
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--limiter-summary", type=Path, help="limiter_instance_summary_5p4G.csv from step 1")
    ap.add_argument("--burnt-raw", type=Path, help="Optional Classhot DTS raw export of the burnt-unit task-force units")
    ap.add_argument("--burnt-test", default="IPC::SCN_CORE_CX816::ATSPEED_CORE_VMIN_K_F5XCRLO_X_CR_F7_5300_ALLCORE_DTS",
                    help="Test used for the burnt units (their program ran F7 5300 ALLCORE, not 5400)")
    a = ap.parse_args()
    a.output.mkdir(parents=True, exist_ok=True)

    mapping = load_mapping(a.tracking)
    coverage, long, test_name = load_data(a.raw, mapping, a.test_regex)
    if long.empty:
        raise ValueError("No parseable Core sensor readings for the requested test")
    cores = core_order(long)
    burnt_points, burnt_html = None, ""
    if a.burnt_raw:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "burnt_units_classhot_20261217"))
        import burnt_units_overlay as burnt
        burnt_raw = burnt.load_strings(a.burnt_raw)
        burnt_points = burnt.overlay_points(burnt_raw, a.burnt_test, ("Core",))
        burnt_table = burnt.summary_table(burnt_raw, a.burnt_test)
        burnt_table = burnt.add_population_percentile(burnt_table, long)
        burnt_table.to_csv(a.output / "burnt_units_temperature_summary.csv", index=False)
        burnt_html = burnt.summary_html(
            burnt_table, a.burnt_test, "Core F7 5300 ALLCORE sensor strings (burnt units' program did not run the 5400 test used for the population; their points and percentiles compare a 5.3 GHz test with the 5.4 GHz population)")
    mapping.to_csv(a.output / "unit_mapping.csv", index=False)
    coverage.drop(columns=["raw_dts"], errors="ignore").to_csv(a.output / "dts_unit_coverage.csv", index=False)
    long.to_csv(a.output / "core_dts_sensor_values.csv", index=False)
    summary = sensor_summary(long, cores)
    summary.to_csv(a.output / "core_dts_sensor_summary.csv", index=False)
    units = unit_core_table(long, cores)
    units.to_csv(a.output / "core_dts_unit_core_table.csv", index=False)
    signal = core_signal(units, cores)
    signal.to_csv(a.output / "core_hotter_signal.csv", index=False)
    lot_signal = per_lot_signal(units, cores)
    lot_signal.to_csv(a.output / "core_hotter_signal_by_lot.csv", index=False)

    coverage_table = coverage.groupby(["Lot", "Test_Program_Name", "DTS_status", "Functional_Bin"], dropna=False) \
        .size().reset_index(name="units")
    highlight = coverage[coverage.Functional_Bin.eq("1902")][["Lot", "Visual_ID", "Test_Program_Name", "DTS_status"]]
    highlighted_available = int(highlight.DTS_status.eq("available").sum())
    top = signal.sort_values("mean_dev_from_unit_mean_C", ascending=False).iloc[0]
    bin_note = (f"Bin 1902: {highlighted_available} of {len(highlight)} units have parseable readings for this test."
                if len(highlight) else "No unit in these lots has functional bin 1902, so nothing is highlighted.")
    limiter_html = ""
    if a.limiter_summary and a.limiter_summary.exists():
        lim = pd.read_csv(a.limiter_summary)
        lim = lim[lim.program.eq("NVLAX62A0H25M10S649")].head(6)[
            ["instance", "cells", "units", "share_of_cells", "units_where_worst_core_limiter", "share_of_units_worst_core"]]
        limiter_html = ("<h2>5.4 GHz Vmin limiter basis (daily POR, NVLAX62A0H25M10S649)</h2>"
                        + lim.to_html(index=False, escape=True, float_format=lambda x: f"{x:.3f}"))
    body = ("<style>body{font-family:Segoe UI,Arial;margin:24px;color:#19283b}table{border-collapse:collapse;font-size:13px}"
            "th,td{border:1px solid #d5deea;padding:5px 9px}th{background:#e8f0fa}h1{color:#102a43}"
            ".highlight td{background:#ffe5ef;color:#8b1241;font-weight:600}.callout{border-left:6px solid #ef1263;"
            "background:#fff1f6;padding:12px;font-weight:700}</style>"
            f"<h1>NVLAX Classhot Core DTS per sensor — 5.4 GHz Vmin limiter</h1><p>{html.escape(test_name)}</p>"
            f"<p class='callout'>{bin_note} Units without readings cannot appear as points.</p>"
            f"<p class='callout'>Units with all {len(cores)} cores present: {len(units)}. Highest mean deviation from the unit "
            f"mean: {top.core} ({top.mean_dev_from_unit_mean_C:+.2f} °C, 95% bootstrap CI "
            f"{top.ci95_low:+.2f} to {top.ci95_high:+.2f}); hottest core in {top.share_hottest:.0%} of units "
            f"(equal chance would be {1 / len(cores):.0%}).</p>"
            "<p>Core DTS comes from the DTS string of the dominant 5.4 GHz Vmin limiter instance; it is a per-test "
            "temperature record. Bin 1902 uses large magenta diamonds with black outlines. Black bars are the median over all lots. "
            "No plot values are clipped. DTS and bins are joined by lot and Visual ID using the latest Classhot "
            "operation-final record; ambiguous differing retests are excluded.</p>"
            + limiter_html
            + burnt_html
            + "<h2>Unit coverage by lot, program and bin</h2>" + coverage_table.to_html(index=False, escape=True)
            + "<h2>All functional bin 1902 units</h2>" + highlight.to_html(index=False, escape=True, classes="highlight")
            + "<h2>Hotter-core signal (per-unit deviation from the cross-core mean)</h2>"
            + signal.to_html(index=False, escape=True, float_format=lambda x: f"{x:.3f}")
            + deviation_figure(units, cores).to_html(full_html=False, include_plotlyjs=True)
            + hottest_figure(signal).to_html(full_html=False, include_plotlyjs=False)
            + "<h2>Median per-core deviation by lot (°C vs unit mean)</h2>"
            + lot_signal.to_html(index=False, escape=True, float_format=lambda x: f"{x:.2f}")
            + "<h2>Highest median core per sensor and lot</h2>" + summary.to_html(index=False, escape=True)
            + heatmap_figure(long, cores).to_html(full_html=False, include_plotlyjs=False)
            + sensor_figure(long, cores, burnt_points, "F7 5300 ALLCORE test").to_html(full_html=False, include_plotlyjs=False))
    (a.output / "core_dts_classhot_report.html").write_text(
        f"<!doctype html><html><head><meta charset='utf-8'></head><body>{body}</body></html>", encoding="utf-8")
    print("Test:", test_name)
    print("Mapped units:", len(mapping), "| coverage:", coverage.groupby(["Functional_Bin", "DTS_status"]).size().to_dict())
    print("Units with readings:", long.unit.nunique(), "| units with all cores:", len(units), "| sensor values:", len(long))
    print(signal.round(3).to_string(index=False))
    print("Output:", a.output)


if __name__ == "__main__":
    main()
