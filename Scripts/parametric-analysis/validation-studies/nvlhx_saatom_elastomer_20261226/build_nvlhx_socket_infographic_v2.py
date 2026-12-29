from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import plotly.graph_objects as go
from plotly.subplots import make_subplots


def life_bins(g: pd.DataFrame) -> pd.DataFrame:
    g = g.dropna(subset=["counter", "vmin"]).copy()
    g["relative_counter"] = g["counter"] - g["counter"].min()
    g["life_bin"] = pd.qcut(g["relative_counter"], q=5, duplicates="drop")
    return g.groupby("life_bin", observed=True).agg(
        units=("visual_id", "size"),
        median_relative_counter=("relative_counter", "median"),
        median_vmin=("vmin", "median"),
        p25_vmin=("vmin", lambda s: s.quantile(.25)),
        p75_vmin=("vmin", lambda s: s.quantile(.75)),
    ).reset_index()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard-data", default=r"R:\Products\NVL\NVL-AX\Analysis\Elastomer and SAATOM Vmin\data")
    ap.add_argument("--nvlax-store", default=r"R:\Products\NVL\NVL-AX\Weekly data pull\Parquet_store_full\parquet")
    ap.add_argument("--output-dir", default=r"R:\Products\NVL\NVL-AX\Analysis\NVLHX_SAATOM_Vmin_analysis")
    a = ap.parse_args()

    dashboard = Path(a.dashboard_data)
    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    paths = sorted(dashboard.glob("UNIVERSAL_BETA_NVLHX484_vmin_with_sort_*.csv"))
    df = pd.concat([pd.read_csv(p, low_memory=False) for p in paths], ignore_index=True)
    df["test_end"] = pd.to_datetime(df["test_end_date"], errors="coerce")
    df["freq"] = pd.to_numeric(df["FREQ"], errors="coerce")
    df["counter"] = pd.to_numeric(df["pcs_sktes11"], errors="coerce")
    df["vmin"] = pd.to_numeric(df["VMIN"], errors="coerce")
    d = df[(df["freq"] == 3.6) & df["vmin"].gt(0)].dropna(
        subset=["visual_id", "facility", "tiu", "elastomer_sheet", "counter", "vmin"]
    ).copy()
    nvlhx_median = float(d["vmin"].median())

    u2_values = []
    for part in sorted(Path(a.nvlax_store).glob("TP=NVLAX*")):
        pf = part / "data.parquet"
        if not pf.exists():
            continue
        names = pq.read_schema(pf).names
        sub2 = "SORT_LOT_U1.U2" if "SORT_LOT_U1.U2" in names else None
        vcol = next((c for c in names if "ILAS_SAAT0_" in c.upper() and c.upper().endswith("_VMIN") and "F5" in c.upper() and "3.600" in c.upper()), None)
        if sub2 is None or vcol is None:
            continue
        u = pq.read_table(pf, columns=[sub2, vcol]).to_pandas()
        u = u[u[sub2].notna() & u[sub2].astype(str).str.strip().ne("")]
        x = pd.to_numeric(u[vcol], errors="coerce")
        u2_values.extend(x[(x > 0) & (x < 3)].dropna().tolist())
    nvlax_median = float(np.median(u2_values))

    summary = d.groupby(["facility", "tiu", "elastomer_sheet"], dropna=False).agg(
        units=("visual_id", "size"),
        median_vmin=("vmin", "median"),
        p25_vmin=("vmin", lambda s: s.quantile(.25)),
        p75_vmin=("vmin", lambda s: s.quantile(.75)),
        min_counter=("counter", "min"),
        max_counter=("counter", "max"),
        first_date=("test_end", "min"),
        last_date=("test_end", "max"),
    ).reset_index()

    # Prefer pairs with at least 300 units. If none, use all pairs.
    candidates = summary[summary["units"] >= 300].copy()
    if candidates.empty:
        candidates = summary.copy()

    good = candidates.sort_values("median_vmin", ascending=True).iloc[0]

    good_df = d[(d["facility"] == good["facility"]) & (d["tiu"] == good["tiu"]) & (d["elastomer_sheet"] == good["elastomer_sheet"])].copy()

    degradation = []
    for _, row in candidates.iterrows():
        g = d[(d["facility"] == row["facility"]) & (d["tiu"] == row["tiu"]) & (d["elastomer_sheet"] == row["elastomer_sheet"])].copy()
        lb = life_bins(g)
        if len(lb) >= 2:
            shift = float(lb.iloc[-1]["median_vmin"] - lb.iloc[0]["median_vmin"])
            degradation.append((shift, float(row["median_vmin"]), row, lb))

    positive = [x for x in degradation if x[0] > 0]
    if positive:
        # The bad socket is the positive-degradation socket with the largest first-to-last rise.
        _, _, bad, bad_life = max(positive, key=lambda x: (x[0], x[1]))
    else:
        _, _, bad, bad_life = max(degradation, key=lambda x: (x[1], x[0]))

    bad_df = d[(d["facility"] == bad["facility"]) & (d["tiu"] == bad["tiu"]) & (d["elastomer_sheet"] == bad["elastomer_sheet"])].copy()
    good_life = life_bins(good_df)

    good_median = float(good_df["vmin"].median())
    bad_median = float(bad_df["vmin"].median())
    gap_mv = (bad_median - good_median) * 1000
    bad_shift_mv = (float(bad_life.iloc[-1]["median_vmin"] - bad_life.iloc[0]["median_vmin"]) * 1000)

    pair_compare = pd.DataFrame([
        {"class": "Good elastomer socket", "facility": good["facility"], "tiu": good["tiu"], "elastomer_sheet": good["elastomer_sheet"], "units": len(good_df), "median_vmin_V": good_median, "p25_vmin_V": good_df["vmin"].quantile(.25), "p75_vmin_V": good_df["vmin"].quantile(.75), "NVLAX_U2_median_V": nvlax_median, "NVLHX_median_V": nvlhx_median, "min_counter": good_df["counter"].min(), "max_counter": good_df["counter"].max()},
        {"class": "Bad elastomer socket", "facility": bad["facility"], "tiu": bad["tiu"], "elastomer_sheet": bad["elastomer_sheet"], "units": len(bad_df), "median_vmin_V": bad_median, "p25_vmin_V": bad_df["vmin"].quantile(.25), "p75_vmin_V": bad_df["vmin"].quantile(.75), "NVLAX_U2_median_V": nvlax_median, "NVLHX_median_V": nvlhx_median, "min_counter": bad_df["counter"].min(), "max_counter": bad_df["counter"].max()},
    ])
    pair_compare.to_csv(out / "nvlhx_good_vs_bad_elastomer_socket.csv", index=False)
    good_life.to_csv(out / "nvlhx_good_elastomer_socket_life.csv", index=False)
    bad_life.to_csv(out / "nvlhx_bad_elastomer_socket_life.csv", index=False)

    fig = make_subplots(
        rows=2, cols=2,
        column_widths=[0.50, 0.50],
        specs=[[{"type": "xy"}, {"type": "xy"}], [{"type": "xy", "colspan": 2}, None]],
        vertical_spacing=0.16,
        subplot_titles=(
            "GOOD socket — 3.600 GHz SA-Atom Vmin distribution",
            "BAD socket — 3.600 GHz SA-Atom Vmin distribution",
            "BAD socket degradation from observed life day zero",
        ),
    )

    fig.add_trace(go.Box(y=good_df["vmin"], name="Good", boxmean=True, marker={"color": "#2E7D32"}, line={"color": "#2E7D32"}), row=1, col=1)
    fig.add_trace(go.Box(y=bad_df["vmin"], name="Bad", boxmean=True, marker={"color": "#C62828"}, line={"color": "#C62828"}), row=1, col=2)

    for row, col in [(1, 1), (1, 2), (2, 1)]:
        fig.add_hline(y=nvlax_median, line={"dash": "dot", "width": 3, "color": "#263238"},
                      annotation_text=f"NVLAX U2 median: {nvlax_median:.3f} V", annotation_position="top right", row=row, col=col)
        fig.add_hline(y=nvlhx_median, line={"dash": "dash", "width": 3, "color": "#EF6C00"},
                      annotation_text=f"NVLHX median: {nvlhx_median:.3f} V", annotation_position="bottom left", row=row, col=col)

    fig.add_trace(go.Scatter(
        x=bad_life["median_relative_counter"], y=bad_life["median_vmin"], mode="lines+markers",
        line={"color": "#C62828", "width": 4}, marker={"size": 11}, name="Bad socket median",
        text=[f"{v:.3f} V" for v in bad_life["median_vmin"]], textposition="top center",
    ), row=2, col=1)
    fig.add_trace(go.Scatter(
        x=bad_life["median_relative_counter"], y=bad_life["p75_vmin"], mode="lines",
        line={"color": "rgba(198,40,40,0.35)", "width": 1}, showlegend=False,
    ), row=2, col=1)
    fig.add_trace(go.Scatter(
        x=bad_life["median_relative_counter"], y=bad_life["p25_vmin"], mode="lines",
        fill="tonexty", fillcolor="rgba(198,40,40,0.14)", line={"color": "rgba(198,40,40,0.35)", "width": 1},
        name="P25-P75 range", showlegend=True,
    ), row=2, col=1)

    fig.update_layout(template="plotly_white", height=1050, width=1500,
                      title={"text": "NVLHX SA-Atom 3.600 GHz Vmin — Elastomer Socket Performance and Life Degradation", "x": 0.5},
                      margin={"l": 80, "r": 60, "t": 130, "b": 80})
    fig.update_yaxes(title_text="Absolute SA-Atom Vmin (V)", row=1, col=1)
    fig.update_yaxes(title_text="Absolute SA-Atom Vmin (V)", row=1, col=2)
    fig.update_xaxes(title_text="", row=1, col=1)
    fig.update_xaxes(title_text="", row=1, col=2)
    fig.update_xaxes(title_text="Relative socket life (pcs_sktes11 counter minus first observed counter)", row=2, col=1)
    fig.update_yaxes(title_text="Absolute SA-Atom 3.600 GHz Vmin (V)", row=2, col=1)

    traffic_note = "The available dashboard source has no TIU + elastomer-sheet pair with 1,000+ units."
    if (summary["units"] >= 1000).any():
        traffic_note = "At least one TIU + elastomer-sheet pair has 1,000+ units in the available source."

    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>NVLHX SA-Atom 3.600 GHz elastomer socket Vmin</title>
    <style>body{{font-family:'Segoe UI',Arial,sans-serif;margin:24px;color:#17202A}}h1{{font-size:28px;margin-bottom:4px}}.sub{{color:#607D8B;margin-bottom:14px}}.summary{{display:flex;gap:14px;margin:14px 0;flex-wrap:wrap}}.card{{border:1px solid #D5D8DC;border-radius:8px;padding:12px 16px;min-width:260px}}.good{{border-left:6px solid #2E7D32}}.bad{{border-left:6px solid #C62828}}.gap{{border-left:6px solid #546E7A}}.note{{background:#F4F6F7;border-left:5px solid #546E7A;padding:10px 14px;margin:10px 0}}table{{border-collapse:collapse}}th,td{{border-bottom:1px solid #D5D8DC;padding:6px 10px;text-align:left}}</style></head><body>
    <h1>NVLHX SA-Atom 3.600 GHz Vmin — Elastomer Socket Issue</h1>
    <div class="sub">Classhot 6248 | NVLHX66C0H13 product family | absolute ILAS SA-Atom Vmin | source date range {d['test_end'].min().date()} to {d['test_end'].max().date()}</div>
    <div class="summary">
      <div class="card good"><b>Good elastomer socket</b><br>{good['facility']} / {good['tiu']} / {good['elastomer_sheet']}<br>{len(good_df)} units | median <b>{good_median:.3f} V</b></div>
      <div class="card bad"><b>Bad elastomer socket</b><br>{bad['facility']} / {bad['tiu']} / {bad['elastomer_sheet']}<br>{len(bad_df)} units | median <b>{bad_median:.3f} V</b></div>
      <div class="card gap"><b>Good-to-bad median gap</b><br><b>{gap_mv:.1f} mV</b></div>
      <div class="card gap"><b>Bad socket life shift</b><br><b>{bad_shift_mv:+.1f} mV</b> from observed first to last socket-life quintile</div>
    </div>
    <div class="note"><b>Reference medians:</b><br>NVLAX U2: dotted dark line at <b>{nvlax_median:.3f} V</b> — median absolute SA-Atom 3.600 GHz Vmin for NVLAX units with U1.U2 geometry.<br>NVLHX: dashed orange line at <b>{nvlhx_median:.3f} V</b> — median absolute SA-Atom 3.600 GHz Vmin across all NVLHX sockets in the displayed source window.</div>
    <div class="note"><b>Traffic check:</b> {traffic_note} The selected bad socket is the pair with the largest positive change across socket-life quintiles; the good socket is the lowest-median representative.</div>
    {fig.to_html(full_html=False, include_plotlyjs='cdn')}
    <h2>Selected socket comparison</h2>{pair_compare.to_html(index=False, float_format=lambda x: f'{x:.4f}', border=0)}
    </body></html>"""

    html_path = out / "nvlhx_saatom_elastomer_report.html"
    html_path.write_text(html, encoding="utf-8")
    print("NVLAX U2 median", nvlax_median)
    print("NVLHX median", nvlhx_median)
    print("Good", dict(good))
    print("Bad", dict(bad))
    print("Gap mV", gap_mv)
    print("Bad shift mV", bad_shift_mv)
    print("HTML", html_path)


if __name__ == "__main__":
    main()
