#!/usr/bin/env python
"""Compare ATOM DTS per sensor / per core across several groups (TRACE get_test_results CSV exports).

Each input CSV has columns: JobName, TestName, ResultType, VisualId, Value
Value = 'SENSOR:val|SENSOR:val|...'  (sensor name <core>S<idx>, e.g. A2S5, C4S12; AON/CCF* are ignored).

Usage:
  build-atom-dts-compare.py --group "NVLAX 25H IDC=path1.csv[;path2.csv]" --group "NVLAX 25H PG=path.csv" ...
The first group is the baseline for the delta heatmaps.
Outputs: HTML report + long CSV + highest-core-per-sensor CSV.
"""
import argparse
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

CORE_ORDER = [f"A{i}" for i in range(4)] + [f"C{i}" for i in range(8)]
GROUP_COLORS = ["#1f77b4", "#2ca02c", "#9467bd", "#8c564b"]
SENSOR_RE = re.compile(r"^([AC]\d+)S(\d+)$")
TEST_NAME = "IPC::SCN_ATOM_CX816::ATSPEED_ATOM_VMIN_K_F5XATLO_X_AT_F7_4600_OCC_DTS"


def load_group(label: str, paths: list[str]) -> pd.DataFrame:
    raw = pd.concat([pd.read_csv(p) for p in paths], ignore_index=True)
    raw = raw[raw["TestName"] == TEST_NAME]
    n_rows = len(raw)
    raw = raw.drop_duplicates(subset="VisualId", keep="last")  # retests: keep last
    print(f"[{label}] rows={n_rows} unique units={len(raw)} jobs={sorted(raw.JobName.unique())}")
    recs = []
    for _, r in raw.iterrows():
        for tok in str(r["Value"]).split("|"):
            if ":" not in tok:
                continue
            name, val = tok.split(":", 1)
            m = SENSOR_RE.match(name.strip())
            if not m:
                continue
            try:
                v = float(val)
            except ValueError:
                continue
            recs.append((label, str(r["JobName"]), str(r["VisualId"]), m.group(1), int(m.group(2)), v))
    return pd.DataFrame(recs, columns=["group", "job", "unit", "core", "sensor", "value"])


def highest_table(long: pd.DataFrame, groups: list[str]) -> pd.DataFrame:
    rows = []
    for g in groups:
        for s, d in long[long.group == g].groupby("sensor"):
            stat = d.groupby("core")["value"].agg(["median", "mean"]).sort_values(["median", "mean"], ascending=False)
            med = stat["median"]  # ties on the (0.5-resolution) median are broken by the mean
            piv = d.pivot_table(index="unit", columns="core", values="value")
            is_max = piv.eq(piv.max(axis=1), axis=0)
            best = med.index[0]
            rows.append(
                dict(group=g, sensor=s, highest_core=best, median=med.iloc[0],
                     runner_up=med.index[1], gap=med.iloc[0] - med.iloc[1],
                     units_where_max=int(is_max[best].sum()), n_units=len(piv))
            )
    return pd.DataFrame(rows)


def panels(long: pd.DataFrame, hi: pd.DataFrame, groups: list[str], seed: int = 7) -> go.Figure:
    rng = np.random.default_rng(seed)
    sensors = sorted(long["sensor"].unique())
    ncols = 4
    nrows = int(np.ceil(len(sensors) / ncols))
    colors = dict(zip(groups, GROUP_COLORS))
    titles = []
    for s in sensors:
        parts = []
        for g in groups:
            h = hi[(hi.group == g) & (hi.sensor == s)]
            parts.append(f"<span style='color:{colors[g]}'>{h.highest_core.iloc[0]}</span>" if len(h) else "-")
        titles.append(f"<b>S{s}</b> highest: " + " / ".join(parts))
    fig = make_subplots(rows=nrows, cols=ncols, subplot_titles=titles, shared_yaxes=True,
                        horizontal_spacing=0.03, vertical_spacing=0.05)
    ymin, ymax = np.percentile(long.value, 0.1), np.percentile(long.value, 99.8)  # clip rare outliers
    pad = (ymax - ymin) * 0.05
    ng = len(groups)
    width = 0.8 / ng
    for i, s in enumerate(sensors):
        row, col = i // ncols + 1, i % ncols + 1
        cores = [c for c in CORE_ORDER if c in set(long[long.sensor == s]["core"])]
        xpos = {c: k for k, c in enumerate(cores)}
        for gi, g in enumerate(groups):
            d = long[(long.group == g) & (long.sensor == s)]
            if d.empty:
                continue
            centre = (gi - (ng - 1) / 2) * width
            x = d["core"].map(xpos).to_numpy(float) + centre + rng.uniform(-width * 0.42, width * 0.42, len(d))
            fig.add_trace(
                go.Scattergl(
                    x=x, y=d["value"], mode="markers", name=g, legendgroup=g, showlegend=False,
                    marker=dict(size=4, color=colors[g], opacity=0.5),
                    customdata=np.c_[d["unit"], d["core"], d["job"]],
                    hovertemplate=g + "<br>%{customdata[1]}S" + str(s) +
                                  "<br>unit %{customdata[0]}<br>%{customdata[2]}<br>DTS %{y:.1f}<extra></extra>",
                ), row=row, col=col)
            med = d.groupby("core")["value"].median()
            hb = hi[(hi.group == g) & (hi.sensor == s)].highest_core.iloc[0]
            fig.add_trace(
                go.Scatter(
                    x=[xpos[c] + centre for c in med.index], y=med.values, mode="markers",
                    marker=dict(symbol="line-ew", size=10, color="black", line=dict(width=2, color="black")),
                    showlegend=False, hoverinfo="skip"), row=row, col=col)
            fig.add_trace(
                go.Scatter(
                    x=[xpos[hb] + centre], y=[med[hb]], mode="markers",
                    marker=dict(symbol="star", size=11, color="#d62728", line=dict(width=1, color="black")),
                    name="highest core", legendgroup="hi", showlegend=False,
                    hovertemplate=f"{g}: highest core {hb} (median %{{y:.2f}})<extra></extra>"), row=row, col=col)
        fig.update_xaxes(tickmode="array", tickvals=list(range(len(cores))), ticktext=cores, tickangle=-90,
                         tickfont=dict(size=9), range=[-0.6, len(cores) - 0.4], row=row, col=col)
        fig.update_yaxes(range=[ymin - pad, ymax + pad], row=row, col=col)
    # legend-only traces: large, fully opaque markers so the group colours are readable
    for g in groups:
        fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name=g, legendgroup=g,
                                 marker=dict(size=18, color=colors[g])), row=1, col=1)
    fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name="highest core", legendgroup="hi",
                             marker=dict(symbol="star", size=20, color="#d62728",
                                         line=dict(width=1, color="black"))), row=1, col=1)
    fig.update_layout(height=320 * nrows + 140, width=1750, template="plotly_white",
                      title=dict(text="ATOM DTS per sensor - jittered by core, group comparison "
                                      "(black bar = median, red star = highest-median core; y-axis clipped to "
                                      "0.1-99.8 percentile)", y=0.995, yanchor="top"),
                      legend=dict(orientation="h", y=1.045, yanchor="bottom", x=0, font=dict(size=22),
                                  itemsizing="constant", itemwidth=40, tracegroupgap=30),
                      margin=dict(t=190, l=50, r=20, b=40))
    return fig


def delta_heatmaps(long: pd.DataFrame, groups: list[str]) -> go.Figure:
    med = long.groupby(["group", "core", "sensor"])["value"].median().reset_index()
    base = med[med.group == groups[0]].pivot(index="core", columns="sensor", values="value")
    cores = [c for c in CORE_ORDER if c in base.index]
    sensors = sorted(long["sensor"].unique())
    others = groups[1:]
    fig = make_subplots(rows=len(others), cols=1, subplot_titles=[f"{g} - {groups[0]} (median DTS delta)" for g in others],
                        vertical_spacing=0.12)
    allz = []
    zs = []
    for g in others:
        m = med[med.group == g].pivot(index="core", columns="sensor", values="value")
        z = (m.reindex(index=cores, columns=sensors) - base.reindex(index=cores, columns=sensors))
        zs.append(z)
        allz.append(np.nanmax(np.abs(z.values)))
    zmax = float(np.nanmax(allz))
    for k, (g, z) in enumerate(zip(others, zs), start=1):
        fig.add_trace(
            go.Heatmap(z=z.values, x=[f"S{s}" for s in sensors], y=cores, zmin=-zmax, zmax=zmax,
                       colorscale="RdBu_r", colorbar=dict(title="delta", len=0.4, y=1 - (k - 0.5) / len(others)),
                       hovertemplate="%{y}%{x}<br>delta %{z:.2f}<extra></extra>"), row=k, col=1)
        fig.update_yaxes(autorange="reversed", row=k, col=1)
    fig.update_layout(height=430 * len(others) + 80, width=1750, template="plotly_white",
                      title="Median DTS delta vs baseline (per core x sensor)")
    return fig


def core_summary(long: pd.DataFrame, groups: list[str]) -> pd.DataFrame:
    # median over units of the per-unit mean of all sensors in the core
    per_unit = long.groupby(["group", "unit", "core"])["value"].mean().reset_index()
    t = per_unit.groupby(["group", "core"])["value"].median().unstack("group")
    t = t.reindex(index=[c for c in CORE_ORDER if c in t.index], columns=groups)
    return t


def html_tables(hi: pd.DataFrame, cs: pd.DataFrame, long: pd.DataFrame, groups: list[str]) -> str:
    units = long.groupby("group")["unit"].nunique()
    info = "".join(f"<span class='chip' style='border-color:{c}'><b>{g}</b>: {units[g]} units</span>"
                   for g, c in zip(groups, GROUP_COLORS))
    counts = hi.groupby("group")["highest_core"].value_counts()
    cnt_rows = "".join(
        f"<tr><td style='text-align:left'>{g}</td><td style='text-align:left'>"
        + ", ".join(f"<b>{c}</b> in {n}/{(hi.group == g).sum()} sensors" for c, n in counts[g].items())
        + "</td></tr>" for g in groups)
    sensors = sorted(hi.sensor.unique())
    head = "<tr><th rowspan=2>Sensor</th>" + "".join(f"<th colspan=4>{g}</th>" for g in groups) + "</tr><tr>" + \
        "".join("<th>highest</th><th>median</th><th>gap</th><th>% units max</th>" for _ in groups) + "</tr>"
    body = ""
    for s in sensors:
        body += f"<tr><td>S{s}</td>"
        for g in groups:
            h = hi[(hi.group == g) & (hi.sensor == s)]
            if h.empty:
                body += "<td>-</td>" * 4
            else:
                r = h.iloc[0]
                body += (f"<td class='hi'>{r.highest_core}</td><td>{r['median']:.2f}</td><td>{r.gap:.2f}</td>"
                         f"<td>{100 * r.units_where_max / r.n_units:.0f}%</td>")
        body += "</tr>"
    core_head = "<tr><th>Core</th>" + "".join(f"<th>{g}</th>" for g in groups) + "</tr>"
    core_body = "".join(
        "<tr><td>" + c + "</td>" + "".join(f"<td>{cs.loc[c, g]:.2f}</td>" for g in groups) + "</tr>" for c in cs.index)
    return (
        "<style>body{font-family:Segoe UI,Arial;margin:12px}table{border-collapse:collapse;font-size:12px;margin:6px 0}"
        "td,th{border:1px solid #ccc;padding:3px 8px;text-align:right}th{background:#eee}"
        ".hi{color:#d62728;font-weight:bold}.chip{display:inline-block;border:2px solid;border-radius:10px;"
        "padding:2px 10px;margin:2px}</style>"
        f"<h3>{TEST_NAME}</h3><div>{info}</div>"
        f"<h4>Highest core - number of sensors</h4><table>{cnt_rows}</table>"
        f"<h4>Per-core DTS (median over units of the per-unit mean over the core's sensors)</h4>"
        f"<table>{core_head}{core_body}</table>"
        f"<h4>Highest core per sensor (by median across units)</h4><table>{head}{body}</table><hr>")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", action="append", required=True, help='"LABEL=csv1;csv2"')
    ap.add_argument("--output-dir", required=True)
    a = ap.parse_args()
    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    parts, groups = [], []
    for spec in a.group:
        label, paths = spec.split("=", 1)
        groups.append(label)
        parts.append(load_group(label, paths.split(";")))
    long = pd.concat(parts, ignore_index=True)
    long.to_csv(out / "atom_dts_compare_long.csv", index=False)

    hi = highest_table(long, groups)
    hi.to_csv(out / "atom_dts_compare_highest_core.csv", index=False)
    cs = core_summary(long, groups)
    cs.to_csv(out / "atom_dts_compare_core_summary.csv")

    f1 = panels(long, hi, groups)
    f2 = delta_heatmaps(long, groups)
    body = (html_tables(hi, cs, long, groups)
            + f1.to_html(full_html=False, include_plotlyjs="inline")
            + f2.to_html(full_html=False, include_plotlyjs=False))
    (out / "atom_dts_compare.html").write_text(
        f"<html><head><meta charset='utf-8'><title>ATOM DTS comparison</title></head><body>{body}</body></html>",
        encoding="utf-8")
    print(hi.groupby("group")["highest_core"].value_counts().to_string())
    print(cs.round(2).to_string())
    print("HTML:", out / "atom_dts_compare.html")


if __name__ == "__main__":
    main()


