#!/usr/bin/env python
"""Per-sensor jittered DTS canvas (one panel per sensor index S#) with the highest core flagged.

Input : ATOM DTS ANALYISIS.xlsx (Unit, Test Name, Session Details = lot, Result = 'SENSOR:val|SENSOR:val|...')
Output: self-contained HTML (plotly) + summary CSV (per-sensor highest core).

Sensor names look like <core><S<idx>> (A0S3 = atom module 0 sensor 3, C5S12 = core 5 sensor 12).
Each panel = one sensor index; x = core (A0-A3, C0-C7) with jitter, y = DTS value per unit.
Highest core per sensor = highest median across units (also reports how many units it is the max in).
"""
import argparse
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

DEFAULT_XLSX = r"\\ger\ec\proj\ha\mmgbd\YBS_share\VminData\ATOM DTS ANALYISIS.xlsx"
CORE_ORDER = [f"A{i}" for i in range(4)] + [f"C{i}" for i in range(8)]
FAMILY_COLOR = {"A": "#1f77b4", "C": "#ff7f0e"}
LOT_SYMBOL = ["circle", "diamond-open", "square", "triangle-up"]
SENSOR_RE = re.compile(r"^([AC]\d+)S(\d+)$")


def load_long(xlsx: Path) -> pd.DataFrame:
    df = pd.read_excel(xlsx)
    lot_col = "Session Details"
    res_col = "Result"
    recs = []
    for _, r in df.iterrows():
        for tok in str(r[res_col]).split("|"):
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
            recs.append((str(r["Unit"]), str(r[lot_col]), m.group(1), int(m.group(2)), v))
    return pd.DataFrame(recs, columns=["unit", "lot", "core", "sensor", "value"])


def summarize(long: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for s, g in long.groupby("sensor"):
        med = g.groupby("core")["value"].median()
        mean = g.groupby("core")["value"].mean()
        best = med.idxmax()
        piv = g.pivot_table(index="unit", columns="core", values="value")
        # units where each core is (tied) max among the cores that have this sensor
        is_max = piv.eq(piv.max(axis=1), axis=0)
        n_units = len(piv)
        order = med.sort_values(ascending=False)
        rows.append(
            dict(
                sensor=f"S{s}",
                highest_core=best,
                median=med[best],
                mean=mean[best],
                units_where_max=int(is_max[best].sum()),
                n_units=n_units,
                pct_units_max=100.0 * is_max[best].sum() / n_units,
                runner_up=order.index[1] if len(order) > 1 else "",
                gap_to_runner_up=(order.iloc[0] - order.iloc[1]) if len(order) > 1 else np.nan,
                n_cores=len(med),
            )
        )
    return pd.DataFrame(rows)


def build_figure(long: pd.DataFrame, summ: pd.DataFrame, seed: int = 7) -> go.Figure:
    rng = np.random.default_rng(seed)
    sensors = sorted(long["sensor"].unique())
    ncols = 5
    nrows = int(np.ceil(len(sensors) / ncols))
    best = summ.set_index("sensor")["highest_core"].to_dict()
    titles = []
    for s in sensors:
        r = summ[summ.sensor == f"S{s}"].iloc[0]
        titles.append(f"<b>S{s}</b> | highest: <b style='color:#d62728'>{r.highest_core}</b> ({r['median']:.1f})")
    fig = make_subplots(
        rows=nrows, cols=ncols, subplot_titles=titles,
        horizontal_spacing=0.035, vertical_spacing=0.06, shared_yaxes=True,
    )
    lots = sorted(long["lot"].unique())
    lot_sym = {l: LOT_SYMBOL[i % len(LOT_SYMBOL)] for i, l in enumerate(lots)}
    ymin, ymax = long["value"].min(), long["value"].max()
    pad = (ymax - ymin) * 0.05

    legend_done_lot, legend_done_fam = set(), set()
    for i, s in enumerate(sensors):
        row, col = i // ncols + 1, i % ncols + 1
        g = long[long.sensor == s]
        cores = [c for c in CORE_ORDER if c in set(g["core"])]
        xpos = {c: k for k, c in enumerate(cores)}
        hb = best[f"S{s}"] if f"S{s}" in best else None
        for lot in lots:
            gl = g[g.lot == lot]
            if gl.empty:
                continue
            x = gl["core"].map(xpos).to_numpy(float) + rng.uniform(-0.3, 0.3, len(gl))
            colors = [("#d62728" if c == hb else FAMILY_COLOR[c[0]]) for c in gl["core"]]
            fig.add_trace(
                go.Scattergl(
                    x=x, y=gl["value"], mode="markers",
                    marker=dict(size=5, color=colors, symbol=lot_sym[lot], opacity=0.65,
                                line=dict(width=0.6, color=colors)),
                    name=lot, legendgroup=lot, showlegend=lot not in legend_done_lot,
                    customdata=np.c_[gl["unit"], gl["core"], gl["lot"]],
                    hovertemplate="%{customdata[1]}S" + str(s) + "<br>unit %{customdata[0]}<br>%{customdata[2]}"
                                  "<br>DTS %{y:.1f}<extra></extra>",
                ),
                row=row, col=col,
            )
            legend_done_lot.add(lot)
        med = g.groupby("core")["value"].median()
        fig.add_trace(
            go.Scatter(
                x=[xpos[c] for c in med.index], y=med.values, mode="markers",
                marker=dict(symbol="line-ew", size=16, color="black", line=dict(width=2.5, color="black")),
                name="median", legendgroup="median", showlegend=(i == 0),
                hovertemplate="median %{y:.2f}<extra></extra>",
            ),
            row=row, col=col,
        )
        fig.update_xaxes(
            tickmode="array", tickvals=list(range(len(cores))), ticktext=cores,
            tickangle=-90, tickfont=dict(size=9), range=[-0.6, len(cores) - 0.4], row=row, col=col,
        )
        fig.update_yaxes(range=[ymin - pad, ymax + pad], row=row, col=col)
    fig.update_layout(
        height=330 * nrows + 100, width=1700, template="plotly_white",
        title="ATOM DTS per sensor - jittered by core (red = highest-median core per sensor, black bar = median)",
        legend=dict(orientation="h", y=1.03, x=0), margin=dict(t=110, l=50, r=20, b=40),
    )
    return fig


def summary_table_html(summ: pd.DataFrame) -> str:
    counts = summ["highest_core"].value_counts()
    top = "".join(
        f"<span class='chip'><b>{c}</b>: highest in {n}/{len(summ)} sensors</span>" for c, n in counts.items()
    )
    body = "".join(
        f"<tr><td>{r.sensor}</td><td class='hi'>{r.highest_core}</td><td>{r['median']:.2f}</td>"
        f"<td>{r['mean']:.2f}</td><td>{r.units_where_max}/{r.n_units} ({r.pct_units_max:.0f}%)</td>"
        f"<td>{r.runner_up}</td><td>{r.gap_to_runner_up:.2f}</td><td>{r.n_cores}</td></tr>"
        for _, r in summ.iterrows()
    )
    return (
        "<style>body{font-family:Segoe UI,Arial;margin:12px}table{border-collapse:collapse;font-size:12px}"
        "td,th{border:1px solid #ccc;padding:3px 8px;text-align:right}th{background:#eee}"
        ".hi{color:#d62728;font-weight:bold}.chip{display:inline-block;background:#fde;border:1px solid #d62728;"
        "border-radius:10px;padding:2px 10px;margin:2px}</style>"
        f"<h3>Highest core per sensor (by median across units)</h3><div>{top}</div><br>"
        "<table><tr><th>Sensor</th><th>Highest core</th><th>Median</th><th>Mean</th><th>Units where it is max</th>"
        f"<th>Runner-up</th><th>Median gap</th><th>#cores</th></tr>{body}</table><hr>"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx", default=DEFAULT_XLSX)
    ap.add_argument("--output-dir", default=str(Path(__file__).parent / "atom_dts_output"))
    a = ap.parse_args()
    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    long = load_long(Path(a.xlsx))
    summ = summarize(long)
    summ.to_csv(out / "atom_dts_highest_core_per_sensor.csv", index=False)
    fig = build_figure(long, summ)
    html = fig.to_html(full_html=False, include_plotlyjs="inline")
    (out / "atom_dts_sensor_jitter.html").write_text(
        f"<html><head><meta charset='utf-8'><title>ATOM DTS per sensor</title></head><body>"
        f"{summary_table_html(summ)}{html}</body></html>",
        encoding="utf-8",
    )
    print(f"units={long.unit.nunique()} sensors={long.sensor.nunique()} points={len(long)}")
    print(summ[["sensor", "highest_core", "median", "units_where_max", "n_units"]].to_string(index=False))
    print(summ["highest_core"].value_counts().to_string())
    print(f"HTML: {out / 'atom_dts_sensor_jitter.html'}")


if __name__ == "__main__":
    main()
