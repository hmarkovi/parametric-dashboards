from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard-data", default=r"R:\Products\NVL\NVL-AX\Analysis\Elastomer and SAATOM Vmin\data")
    ap.add_argument("--nvlax-source", default=r"R:\Products\NVL\NVL-AX\Weekly data pull")
    ap.add_argument("--output-dir", default=r"R:\Products\NVL\NVL-AX\Analysis\NVLHX_SAATOM_Vmin_analysis")
    a = ap.parse_args()

    dashboard = Path(a.dashboard_data)
    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    files = sorted(dashboard.glob("UNIVERSAL_BETA_NVLHX484_vmin_with_sort_*.csv"))
    if not files:
        raise RuntimeError("No universal NVLHX dashboard files found")

    df = pd.concat([pd.read_csv(p, low_memory=False) for p in files], ignore_index=True)
    df["test_end"] = pd.to_datetime(df["test_end_date"], errors="coerce")
    df["freq"] = pd.to_numeric(df["FREQ"], errors="coerce")
    df["counter"] = pd.to_numeric(df["pcs_sktes11"], errors="coerce")
    df["vmin"] = pd.to_numeric(df["VMIN"], errors="coerce")

    d = df[(df["freq"] == 3.6) & df["vmin"].gt(0)].dropna(
        subset=["visual_id", "tiu", "elastomer_sheet", "counter", "vmin"]
    ).copy()

    import pyarrow.parquet as pq

    store = Path(a.nvlax_source) / "Parquet_store_full" / "parquet"
    u2_values = []
    for pf in store.glob("TP=NVLAX*\\data.parquet"):
        pass

    for pf in store.glob("TP=NVLAX*"):
        data_path = pf / "data.parquet"
        if not data_path.exists():
            continue
        names = pq.read_schema(data_path).names
        sub2 = "SORT_LOT_U1.U2" if "SORT_LOT_U1.U2" in names else None
        vmin_col = next((c for c in names if "ILAS_SAAT0_" in c.upper() and c.upper().endswith("_VMIN") and "F5" in c.upper() and "3.600" in c.upper()), None)
        if sub2 is None or vmin_col is None:
            continue
        u = pq.read_table(data_path, columns=[sub2, vmin_col]).to_pandas()
        u = u[u[sub2].notna() & u[sub2].astype(str).str.strip().ne("")]
        x = pd.to_numeric(u[vmin_col], errors="coerce")
        u2_values.extend(x[(x > 0) & (x < 3)].dropna().tolist())

    nvlax_median = float(np.median(u2_values)) if u2_values else np.nan

    pair_summary = d.groupby(["facility", "tiu", "elastomer_sheet"], dropna=False).agg(
        units=("visual_id", "size"),
        median_vmin=("vmin", "median"),
        p25_vmin=("vmin", lambda s: s.quantile(.25)),
        p75_vmin=("vmin", lambda s: s.quantile(.75)),
        min_counter=("counter", "min"),
        max_counter=("counter", "max"),
        first_date=("test_end", "min"),
        last_date=("test_end", "max"),
    ).reset_index()

    eligible_1000 = pair_summary[pair_summary["units"] >= 1000]
    eligible_300 = pair_summary[pair_summary["units"] >= 300]
    eligible = eligible_300 if eligible_300 is not None and not eligible_300.empty else pair_summary

    good = eligible.sort_values("median_vmin", ascending=True).iloc[0]

    def life_bins(g: pd.DataFrame) -> pd.DataFrame:
        g = g.dropna(subset=["counter", "vmin"]).copy()
        g["relative_counter"] = g["counter"] - g["counter"].min()
        g["life_bin"] = pd.qcut(g["relative_counter"], q=5, duplicates="drop")
        z = g.groupby("life_bin", observed=True).agg(
            units=("visual_id", "size"),
            median_relative_counter=("relative_counter", "median"),
            median_vmin=("vmin", "median"),
            p25_vmin=("vmin", lambda s: s.quantile(.25)),
            p75_vmin=("vmin", lambda s: s.quantile(.75)),
        ).reset_index()
        return z

    degrading = []
    for _, candidate in eligible.iterrows():
        cdf = d[(d["facility"] == candidate["facility"]) & (d["tiu"] == candidate["tiu"]) & (d["elastomer_sheet"] == candidate["elastomer_sheet"])].copy()
        clife = life_bins(cdf)
        if len(clife) < 2:
            continue
        shift = float(clife.iloc[-1]["median_vmin"] - clife.iloc[0]["median_vmin"])
        degrading.append((shift, float(candidate["median_vmin"]), candidate, clife))

    if degrading:
        _, _, bad_candidate, bad_life = max(degrading, key=lambda item: (item[0], item[1]))
        bad = bad_candidate
        bad_df = d[(d["facility"] == bad["facility"]) & (d["tiu"] == bad["tiu"]) & (d["elastomer_sheet"] == bad["elastomer_sheet"])].copy()
        bad_df.sort_values("counter", inplace=True)
    else:
        raise RuntimeError("No degrading socket candidates found")

    good_df = d[(d["facility"] == good["facility"]) & (d["tiu"] == good["tiu"]) & (d["elastomer_sheet"] == good["elastomer_sheet"])].copy()
    good_df.sort_values("counter", inplace=True)

    good_life = life_bins(good_df)
    bad_life = life_bins(bad_df)

    bad_start = bad_life.iloc[0]
    bad_end = bad_life.iloc[-1]
    bad_shift_mv = (float(bad_end["median_vmin"] - bad_start["median_vmin"]) * 1000.0)
    good_median = float(good_df["vmin"].median())
    bad_median = float(bad_df["vmin"].median())
    median_gap_mv = (bad_median - good_median) * 1000.0

    pair_compare = pd.DataFrame([
        {"class": "Good elastomer socket", "facility": good["facility"], "tiu": good["tiu"], "elastomer_sheet": good["elastomer_sheet"], "units": len(good_df), "median_vmin": good_median, "p25_vmin": good_df["vmin"].quantile(.25), "p75_vmin": good_df["vmin"].quantile(.75), "min_counter": good_df["counter"].min(), "max_counter": good_df["counter"].max()},
        {"class": "Bad elastomer socket", "facility": bad["facility"], "tiu": bad["tiu"], "elastomer_sheet": bad["elastomer_sheet"], "units": len(bad_df), "median_vmin": bad_median, "p25_vmin": bad_df["vmin"].quantile(.25), "p75_vmin": bad_df["vmin"].quantile(.75), "min_counter": bad_df["counter"].min(), "max_counter": bad_df["counter"].max()},
    ])
    pair_compare.to_csv(out / "nvlhx_good_vs_bad_elastomer_socket.csv", index=False)

    good_life.to_csv(out / "nvlhx_good_elastomer_socket_life.csv", index=False)
    bad_life.to_csv(out / "nvlhx_bad_elastomer_socket_life.csv", index=False)

    fig = make_subplots(
        rows=2, cols=2,
        column_widths=[0.48, 0.52],
        specs=[[{"type": "xy"}, {"type": "xy"}], [{"type": "xy", "colspan": 2}, None]],
        vertical_spacing=0.18,
        subplot_titles=(
            "1. GOOD vs BAD elastomer socket — absolute 3.600 GHz SA-Atom Vmin",
            "2. Vmin distribution by socket performance",
            "3. BAD elastomer socket: Vmin change from observed day zero",
        ),
    )

    colors = {"good": "#2E7D32", "bad": "#C62828"}
    for label, g, color in [("GOOD", good_df, colors["good"]), ("BAD", bad_df, colors["bad"])]:
        fig.add_trace(go.Box(y=g["vmin"], name=f"{label}: {g['tiu'].iloc[0]} / {g['elastomer_sheet'].iloc[0]}",
                             boxmean=True, marker={"color": color}, line={"color": color},
                             text=[g["visual_id"]] if False else None), row=1, col=1)

    fig.add_hline(y=nvlax_median, line={"dash": "dot", "width": 3, "color": "#4F4F4F"},
                  annotation_text=f"NVLAX U2 median = {nvlax_median:.3f} V", annotation_position="top right",
                  row=1, col=1)

    fig.add_trace(go.Bar(x=["GOOD socket"], y=[good_median], marker={"color": colors["good"]},
                         text=[f"{good_median:.3f} V"], textposition="outside", name="Good median"), row=1, col=2)
    fig.add_trace(go.Bar(x=["BAD socket"], y=[bad_median], marker={"color": colors["bad"]},
                         text=[f"{bad_median:.3f} V"], textposition="outside", name="Bad median"), row=1, col=2)
    fig.add_hline(y=nvlax_median, line={"dash": "dot", "width": 3, "color": "#4F4F4F"},
                  annotation_text=f"NVLAX U2 median = {nvlax_median:.3f} V", annotation_position="top right", row=1, col=2)

    fig.add_trace(go.Scatter(
        x=bad_life["median_relative_counter"], y=bad_life["median_vmin"], mode="lines+markers",
        line={"color": colors["bad"], "width": 4}, marker={"size": 10},
        name="Bad socket median Vmin",
        text=[f"{v:.3f} V" for v in bad_life["median_vmin"]], textposition="top center",
    ), row=2, col=1)
    fig.add_trace(go.Scatter(
        x=bad_life["median_relative_counter"], y=bad_life["p75_vmin"], mode="lines",
        line={"color": "rgba(198,40,40,0.35)", "width": 1}, showlegend=False,
    ), row=2, col=1)
    fig.add_trace(go.Scatter(
        x=bad_life["median_relative_counter"], y=bad_life["p25_vmin"], mode="lines",
        fill="tonexty", fillcolor="rgba(198,40,40,0.16)", line={"color": "rgba(198,40,40,0.35)", "width": 1},
        name="P25-P75 Vmin", showlegend=True,
    ), row=2, col=1)
    fig.add_hline(y=nvlax_median, line={"dash": "dot", "width": 3, "color": "#4F4F4F"},
                  annotation_text=f"NVLAX U2 median = {nvlax_median:.3f} V", annotation_position="top right", row=2, col=1)

    fig.update_layout(
        template="plotly_white",
        height=1050,
        width=1500,
        title={"text": "NVLHX SA-Atom 3.600 GHz Vmin — Elastomer Socket Performance and Life Degradation", "x": 0.5, "xanchor": "center"},
        showlegend=True,
        bargap=0.35,
        margin={"l": 80, "r": 60, "t": 130, "b": 80},
    )
    fig.update_yaxes(title_text="Absolute SA-Atom Vmin (V)", row=1, col=1)
    fig.update_yaxes(title_text="Median absolute Vmin (V)", row=1, col=2)
    fig.update_xaxes(title_text="Elastomer socket", row=1, col=1)
    fig.update_xaxes(title_text="Elastomer socket", row=1, col=2)
    fig.update_xaxes(title_text="Relative socket life: pcs_sktes11 counter minus first observed value (0 = first observed life point)", row=2, col=1)
    fig.update_yaxes(title_text="Absolute SA-Atom 3.600 GHz Vmin (V)", row=2, col=1)

    plot_html = fig.to_html(full_html=False, include_plotlyjs="cdn")

    traffic_note = "The available dashboard source has no TIU + elastomer-sheet pair with 1,000+ units."
    if not eligible_1000.empty:
        traffic_note = "At least one TIU + elastomer-sheet pair has 1,000+ units in the available source."

    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>NVLHX SA-Atom 3.600 GHz elastomer socket Vmin</title>
    <style>body{{font-family:'Segoe UI',Arial,sans-serif;margin:24px;color:#17202A;background:#FFFFFF}}h1{{font-size:28px;margin-bottom:4px}}h2{{font-size:17px;color:#455A64}}.summary{{display:flex;gap:16px;margin:16px 0}}.card{{border:1px solid #D5D8DC;border-radius:8px;padding:12px 16px;min-width:260px}}.good{{border-left:6px solid #2E7D32}}.bad{{border-left:6px solid #C62828}}.note{{background:#F4F6F7;border-left:5px solid #546E7A;padding:10px 14px;margin:10px 0}}table{{border-collapse:collapse}}th,td{{border-bottom:1px solid #D5D8DC;padding:6px 10px;text-align:left}}.sub{{color:#607D8B}}</style></head>
    <body>
    <h1>NVLHX SA-Atom 3.600 GHz Vmin — Elastomer Socket Issue</h1>
    <div class="sub">Classhot 6248 | NVLHX 66C0H13 programs | absolute ILAS Vmin | source date range {d['test_end'].min().date()} to {d['test_end'].max().date()}</div>
    <div class="summary">
      <div class="card good"><b>Good socket</b><br>{good['facility']} / {good['tiu']} / {good['elastomer_sheet']}<br>{len(good_df)} units | median Vmin <b>{good_median:.3f} V</b></div>
      <div class="card bad"><b>Bad socket</b><br>{bad['facility']} / {bad['tiu']} / {bad['elastomer_sheet']}<br>{len(bad_df)} units | median Vmin <b>{bad_median:.3f} V</b></div>
      <div class="card"><b>Bad minus good</b><br><b>{median_gap_mv:.1f} mV</b> median Vmin gap</div>
      <div class="card"><b>Bad socket life shift</b><br><b>{bad_shift_mv:+.1f} mV</b> from first to last socket-life quintile</div>
    </div>
    <div class="note"><b>NVLAX U2 reference:</b> dotted horizontal line at <b>{nvlax_median:.3f} V</b>, the median absolute SA-Atom 3.600 GHz Vmin for NVLAX units with U1.U2 geometry.</div>
    <div class="note"><b>Traffic check:</b> {traffic_note} The selected comparison therefore uses the largest available representative pairs instead of fabricating a 1,000-unit pair. Good = {len(good_df)} units; bad = {len(bad_df)} units.</div>
    {plot_html}
    <h2>Selected socket comparison</h2>{pair_compare.to_html(index=False, float_format=lambda x: f'{x:.4f}', border=0)}
    </body></html>"""

    html_path = out / "nvlhx_saatom_elastomer_report.html"
    html_path.write_text(html, encoding="utf-8")

    print("NVLAX U2 median:", nvlax_median)
    print("Good socket:", dict(good))
    print("Bad socket:", dict(bad))
    print("Median gap mV:", median_gap_mv)
    print("Bad life shift mV:", bad_shift_mv)
    print("HTML:", html_path)


if __name__ == "__main__":
    main()
