"""Build a sensor-level Classhot DTS report from an AQUA raw export and unit mapping."""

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

TEST = "IPC::SCN_ATOM_CX816::ATSPEED_ATOM_VMIN_K_F5XATLO_X_AT_F7_4600_OCC_DTS"
SENSOR = re.compile(r"^([AC]\d+)S(\d+)$")
CORES = [f"A{i}" for i in range(4)] + [f"C{i}" for i in range(8)]
COLORS = ["#1261a0", "#008f85", "#bc6c25", "#7952b3", "#aa4565", "#777d23"]


def column(frame: pd.DataFrame, *candidates: str) -> str:
    normalized = {re.sub(r"[^a-z0-9]", "", str(c).lower()): c for c in frame.columns}
    for candidate in candidates:
        key = re.sub(r"[^a-z0-9]", "", candidate.lower())
        if key in normalized:
            return normalized[key]
    raise ValueError(f"Missing column; expected {candidates}, found {list(frame.columns)}")


def load_data(raw_path: Path, mapping_path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    mapping = pd.read_csv(mapping_path, dtype=str, keep_default_na=False)
    if mapping.duplicated(["Lot", "Visual_ID"]).any():
        raise ValueError("Mapping contains duplicate lot/visual-ID keys")
    raw = pd.read_csv(raw_path, dtype=str, keep_default_na=False, low_memory=False)
    vid = column(raw, "VISUAL_ID", "Visual ID", "VisualId")
    test = column(raw, "TEST_NAME", "TestName", "Test Name")
    value = column(raw, "TEST_RESULT", "Value", "Test Result")
    lot = column(raw, "LOTFROMFS", "LotFromFs", "LOT", "Lot")
    raw = raw.loc[raw[test].str.strip().eq(TEST), [vid, lot, value]].copy()
    raw.columns = ["Visual_ID", "Lot", "raw_dts"]
    for key in ["Visual_ID", "Lot"]:
        mapping[key] = mapping[key].str.strip().str.upper()
        raw[key] = raw[key].str.strip().str.upper()
    raw["raw_dts"] = raw["raw_dts"].str.strip()
    raw = raw.loc[raw.raw_dts.ne("")].drop_duplicates()
    # Do not silently select a retest when the export cannot establish which is latest.
    conflicts = raw.groupby(["Lot", "Visual_ID"]).raw_dts.nunique()
    conflicts = conflicts[conflicts.gt(1)].index
    raw = raw.set_index(["Lot", "Visual_ID"])
    raw = raw.loc[~raw.index.isin(conflicts)].reset_index().drop_duplicates(["Lot", "Visual_ID"])
    coverage = mapping.merge(raw, on=["Lot", "Visual_ID"], how="left", validate="one_to_one")
    coverage["DTS_status"] = np.where(coverage.raw_dts.notna(), "available", "missing or blank")
    coverage.loc[pd.MultiIndex.from_frame(coverage[["Lot", "Visual_ID"]]).isin(conflicts), "DTS_status"] = "ambiguous retests"
    records = []
    for row in coverage.itertuples(index=False):
        if row.DTS_status != "available":
            continue
        for token in row.raw_dts.split("|"):
            name, sep, text = token.partition(":")
            m = SENSOR.fullmatch(name.strip())
            if not sep or not m or m.group(1) not in CORES:
                continue
            try:
                value = float(text.strip())
            except ValueError:
                continue
            if np.isfinite(value):
                records.append((row.Lot, row.Visual_ID, row.Functional_Bin, row.Test_Program_Name,
                                m.group(1), int(m.group(2)), value))
    long = pd.DataFrame(records, columns=["lot", "unit", "bin", "program", "core", "sensor", "dts"])
    parsed = set(zip(long.lot, long.unit))
    bad = coverage.apply(lambda r: r.DTS_status == "available" and (r.Lot, r.Visual_ID) not in parsed, axis=1)
    coverage.loc[bad, "DTS_status"] = "no parseable A/C sensors"
    return coverage, long


def summarize(long: pd.DataFrame) -> pd.DataFrame:
    results = []
    for (lot, sensor), rows in long.groupby(["lot", "sensor"], sort=True):
        stats = rows.groupby("core").dts.agg(["median", "mean"]).sort_values(["median", "mean"], ascending=False)
        pivot = rows.pivot_table(index="unit", columns="core", values="dts", aggfunc="mean")
        best = stats.index[0]
        results.append({"lot": lot, "sensor": sensor, "highest_core": best,
                        "median": stats.iloc[0]["median"], "runner_up": stats.index[1] if len(stats) > 1 else "",
                        "median_gap": stats.iloc[0]["median"] - stats.iloc[1]["median"] if len(stats) > 1 else np.nan,
                        "units_where_tied_or_highest": int(pivot[best].eq(pivot.max(axis=1)).sum()),
                        "units_with_sensor": len(pivot)})
    return pd.DataFrame(results)


def figure(long: pd.DataFrame, burnt_points: pd.DataFrame | None = None) -> go.Figure:
    sensors = sorted(long.sensor.unique())
    ncols = 4
    nrows = int(np.ceil(len(sensors) / ncols))
    fig = make_subplots(rows=nrows, cols=ncols, subplot_titles=[f"S{s}" for s in sensors],
                        horizontal_spacing=0.035, vertical_spacing=min(0.06, 0.3 / nrows), shared_yaxes=True)
    rng = np.random.default_rng(7)
    lots = sorted(long.lot.unique())
    legend_seen = set()
    for idx, sensor in enumerate(sensors):
        row, col = divmod(idx, ncols)
        for li, lot in enumerate(lots):
            data = long[(long.sensor == sensor) & (long.lot == lot)]
            for highlighted in (False, True):
                d = data[(data["bin"] == "1902") == highlighted]
                if d.empty:
                    continue
                x = d.core.map({c: i for i, c in enumerate(CORES)}).to_numpy(float) + rng.uniform(-0.3, 0.3, len(d))
                label = f"{lot} — bin 1902" if highlighted else f"{lot} — other bins"
                fig.add_trace(go.Scattergl(x=x, y=d.dts, mode="markers", name=label,
                    legendgroup=label, showlegend=label not in legend_seen,
                    marker=dict(size=12 if highlighted else 4, color="#ef1263" if highlighted else COLORS[li % len(COLORS)],
                                opacity=1 if highlighted else 0.45, symbol="diamond" if highlighted else "circle",
                                line=dict(color="#121212", width=1.5 if highlighted else 0)),
                    customdata=np.column_stack([d.unit, d.core, d["bin"], d.program, d.lot]),
                    hovertemplate="Lot %{customdata[4]}<br>Unit %{customdata[0]}<br>Core %{customdata[1]}"
                                  "<br>Functional bin %{customdata[2]}<br>Program %{customdata[3]}"
                                  f"<br>Sensor S{sensor}<br>DTS %{{y:.2f}} °C<extra></extra>"), row=row + 1, col=col + 1)
                legend_seen.add(label)
        medians = long[long.sensor == sensor].groupby("core").dts.median()
        fig.add_trace(go.Scatter(x=[CORES.index(core) for core in medians.index], y=medians.values,
                                 mode="markers", marker=dict(symbol="line-ew", size=15, color="black",
                                                             line=dict(width=2, color="black")),
                                 name="All-lot median", legendgroup="median", showlegend=(idx == 0)),
                      row=row + 1, col=col + 1)
        fig.update_xaxes(tickmode="array", tickvals=list(range(len(CORES))), ticktext=CORES,
                         tickangle=-90, tickfont=dict(size=9), row=row + 1, col=col + 1)
    if burnt_points is not None:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "burnt_units_classhot_20261217"))
        import burnt_units_overlay as burnt
        burnt.add_overlay(fig, burnt_points, [int(s) for s in sensors], CORES, ncols, "F7 4600 OCC test")
    fig.update_layout(height=315 * nrows + 140, width=1750, template="plotly_white",
                      title="Classhot Atom DTS by sensor and core — bin 1902 highlighted",
                      legend=dict(orientation="h", y=1.04), margin=dict(t=150, b=50))
    return fig


def delta_figure(long: pd.DataFrame) -> go.Figure | None:
    lots = sorted(long.lot.unique())
    if len(lots) < 2:
        return None
    medians = long.groupby(["lot", "core", "sensor"]).dts.median()
    baseline = medians.loc[lots[0]].unstack("sensor")
    sensors = sorted(long.sensor.unique())
    cores = [core for core in CORES if core in long.core.unique()]
    diffs = [(medians.loc[lot].unstack("sensor").reindex(index=cores, columns=sensors)
              - baseline.reindex(index=cores, columns=sensors)) for lot in lots[1:]]
    limit = max(float(np.nanmax(np.abs(diff.to_numpy()))) for diff in diffs)
    limit = limit or 1.0
    fig = make_subplots(rows=len(diffs), cols=1,
                        subplot_titles=[f"{lot} − {lots[0]}" for lot in lots[1:]])
    for i, diff in enumerate(diffs, 1):
        fig.add_trace(go.Heatmap(z=diff.to_numpy(), x=[f"S{s}" for s in sensors], y=cores,
                                coloraxis="coloraxis", hovertemplate="%{y}%{x}: %{z:.2f} °C<extra></extra>"),
                      row=i, col=1)
        fig.update_yaxes(autorange="reversed", row=i, col=1)
    fig.update_layout(height=360 * len(diffs) + 100, width=1750, template="plotly_white",
                      title="Per-core, per-sensor median DTS difference vs first lot",
                      coloraxis=dict(colorscale="RdBu_r", cmin=-limit, cmax=limit, colorbar=dict(title="Δ °C")))
    return fig


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True, type=Path)
    ap.add_argument("--mapping", required=True, type=Path)
    ap.add_argument("--diagnostics", type=Path, help="Optional all-DTS raw string export for bin 1902 units")
    ap.add_argument("--burnt-raw", type=Path, help="Optional Classhot DTS raw export of the burnt-unit task-force units")
    ap.add_argument("--output", required=True, type=Path)
    a = ap.parse_args()
    a.output.mkdir(parents=True, exist_ok=True)
    coverage, long = load_data(a.raw, a.mapping)
    burnt_points, burnt_html = None, ""
    if a.burnt_raw:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "burnt_units_classhot_20261217"))
        import burnt_units_overlay as burnt
        burnt_raw = burnt.load_strings(a.burnt_raw)
        burnt_points = burnt.overlay_points(burnt_raw, TEST, ("Atom", "Core"))
        burnt_table = burnt.summary_table(burnt_raw, TEST)
        burnt_table = burnt.add_population_percentile(burnt_table, long)
        burnt_table.to_csv(a.output / "burnt_units_temperature_summary.csv", index=False)
        burnt_html = burnt.summary_html(burnt_table, TEST, "Atom F7 4600 OCC sensor strings (A0-A3, C0-C7)")
    if a.diagnostics:
        diag = pd.read_csv(a.diagnostics, dtype=str, keep_default_na=False, low_memory=False)
        diag = diag[diag.TEST_RESULT.str.strip().ne("") & ~diag.TEST_NAME.str.startswith("TESTTIME")].copy()
        diag["has_atom_sensor"] = diag.TEST_RESULT.str.contains(r"(?:^|\|)A[0-3]S\d+\s*:", regex=True)
        counts = diag.groupby(["LOTFROMFS", "VISUAL_ID"]).TEST_NAME.nunique().rename("DTS_named_non_time_tests")
        sensor_counts = (diag[diag.has_atom_sensor].groupby(["LOTFROMFS", "VISUAL_ID"]).TEST_NAME.nunique()
                         .rename("Atom_sensor_string_tests"))
        counts = pd.concat([counts, sensor_counts], axis=1).fillna(0).astype(int).reset_index()
        coverage = coverage.merge(counts, left_on=["Lot", "Visual_ID"], right_on=["LOTFROMFS", "VISUAL_ID"], how="left")
        coverage = coverage.drop(columns=["LOTFROMFS", "VISUAL_ID"])
        for col in ["DTS_named_non_time_tests", "Atom_sensor_string_tests"]:
            coverage[col] = coverage[col].astype("Int64")
    coverage.drop(columns=["raw_dts"], errors="ignore").to_csv(a.output / "dts_unit_coverage.csv", index=False)
    if long.empty:
        raise ValueError("No parseable sensor-level readings for the requested test")
    long.to_csv(a.output / "atom_dts_sensor_values.csv", index=False)
    summary = summarize(long)
    summary.to_csv(a.output / "atom_dts_sensor_summary.csv", index=False)
    core_summary = (long.groupby(["lot", "unit", "core"]).dts.mean()
                    .groupby(["lot", "core"]).median().unstack("core").reset_index())
    core_summary.to_csv(a.output / "atom_dts_core_summary.csv", index=False)
    atom = long[long.core.isin(["A0", "A1", "A2", "A3"])]
    matched = atom.groupby(["lot", "unit", "sensor", "core"]).dts.mean().unstack("core")
    matched = matched.dropna(subset=["A0", "A1", "A2", "A3"])
    matched["delta"] = (matched.A0 + matched.A2 - matched.A1 - matched.A3) / 2
    paired = matched.groupby(["lot", "unit"]).delta.mean().reset_index(name="mean_matched_sensor_delta_C")
    paired.to_csv(a.output / "atom_pair_delta_by_unit.csv", index=False)
    pair_summary = paired.groupby("lot").mean_matched_sensor_delta_C.agg(
        units="count", median_delta_C="median", units_positive=lambda x: int((x > 0).sum())).reset_index()
    coverage_table = coverage.groupby(["Lot", "DTS_status", "Functional_Bin"], dropna=False).size().reset_index(name="units")
    highlight_cols = ["Lot", "Visual_ID", "Test_Program_Name", "DTS_status"]
    highlight_cols += [col for col in ["DTS_named_non_time_tests", "Atom_sensor_string_tests"] if col in coverage]
    highlight = coverage[coverage.Functional_Bin.eq("1902")][highlight_cols]
    highlighted_available = int(highlight.DTS_status.eq("available").sum())
    title = html.escape(TEST)
    body = ("<style>body{font-family:Segoe UI,Arial;margin:24px;color:#19283b}table{border-collapse:collapse;font-size:13px}"
            "th,td{border:1px solid #d5deea;padding:5px 9px}th{background:#e8f0fa}h1{color:#102a43}"
            ".highlight td{background:#ffe5ef;color:#8b1241;font-weight:600}.callout{border-left:6px solid #ef1263;"
            "background:#fff1f6;padding:12px;font-weight:700}</style>"
            f"<h1>NVLAX Classhot Atom DTS per sensor</h1><p>{title}</p>"
            f"<p class='callout'>Bin 1902: {highlighted_available} of {len(highlight)} units have parseable readings for this F7 test. "
            "Units without readings cannot appear as points.</p>"
            + burnt_html +
            "<p>The additional DTS-named string check includes calibration records and is not equivalent to sensor temperature; "
            "TESTTIME entries are excluded from its counts. Blank counts mean that unit was not included in that diagnostic pull.</p>"
            "<p>Bin 1902 uses large magenta diamonds with black outlines. All other bins use smaller colored circles; "
            "hover for unit, lot, program and bin. Black bars show the median across all lots. No plot values are clipped. "
            "The median ranking uses all returned units; ties are broken by mean. "
            "AQUA was configured for latest Classhot records; ambiguous differing retests are excluded. "
            "DTS and bins are joined by lot and Visual ID; the DTS export does not contain a session ID, "
            "so a precise retest-session match cannot be verified.</p>"
            "<h2>Unit coverage by lot and bin</h2>" + coverage_table.to_html(index=False, escape=True)
            + "<h2>All functional bin 1902 units</h2>" + highlight.to_html(index=False, escape=True, classes="highlight")
            + "<h2>Per-core DTS: median of each unit's mean over its available sensors</h2>"
            + core_summary.to_html(index=False, escape=True, float_format=lambda x: f"{x:.2f}")
                        + "<h2>Illustrative pairing: A0/A2 minus A1/A3</h2>"
                        + "<p>For each unit, compare matched sensor indices across all four Atom cores, then average the differences. "
                            "This is a numerical grouping, not a claim about physical topology.</p>"
                        + pair_summary.to_html(index=False, escape=True, float_format=lambda x: f"{x:.2f}")
            + "<h2>Highest median core per sensor and lot</h2>" + summary.to_html(index=False, escape=True)
            + figure(long, burnt_points).to_html(full_html=False, include_plotlyjs=True))
    delta = delta_figure(long)
    if delta is not None:
        body += delta.to_html(full_html=False, include_plotlyjs=False)
    (a.output / "atom_dts_classhot_report.html").write_text(f"<!doctype html><html><head><meta charset='utf-8'></head><body>{body}</body></html>", encoding="utf-8")
    print("Coverage:", coverage.groupby(["Functional_Bin", "DTS_status"]).size().to_dict())
    print("Units with readings:", long.unit.nunique(), "sensor values:", len(long))
    print("Output:", a.output)


if __name__ == "__main__":
    main()