from __future__ import annotations

import argparse
import glob
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots


def streaming_nvlax_u2(source_dir: Path, days: int) -> pd.DataFrame:
    import pyarrow.parquet as pq

    store = source_dir / "Parquet_store_full" / "parquet"
    records: list[dict] = []
    if store.exists():
        partitions = sorted(store.glob("TP=NVLAX*"))
        for part in partitions:
            pf = part / "data.parquet"
            if not pf.exists():
                continue
            schema = pq.read_schema(pf)
            names = schema.names
            sub2 = "SORT_LOT_U1.U2" if "SORT_LOT_U1.U2" in names else None
            vmin = next((c for c in names if "ILAS_SAAT0_" in c.upper() and c.upper().endswith("_VMIN") and "F5" in c.upper() and "3.600" in c.upper()), None)
            fem = next((c for c in names if "FEM" in c.upper() and "950MV" in c.upper() and "HVT_ATOMALL" in c.upper()), None)
            if sub2 is None or vmin is None or fem is None:
                continue
            d = pq.read_table(pf, columns=[sub2, vmin, fem]).to_pandas()
            d = d[d[sub2].notna() & d[sub2].astype(str).str.strip().ne("")]
            d["ratio_fem950"] = pd.to_numeric(d[vmin], errors="coerce") / pd.to_numeric(d[fem], errors="coerce")
            d["test_end"] = pd.NaT
            records.append(d[["ratio_fem950", "test_end"]])
    if not records:
        return pd.DataFrame(columns=["ratio_fem950", "test_end"])
    return pd.concat(records, ignore_index=True)


def read_dashboard_files(source_dir: Path) -> pd.DataFrame:
    frames = []
    for p in sorted(source_dir.glob("NVLHX484_DLCP_*.csv")):
        d = pd.read_csv(p, low_memory=False)
        d["source_file"] = p.name
        frames.append(d)
    for p in sorted(source_dir.glob("NVLHX484_atom_vmin_freq_*.csv")):
        d = pd.read_csv(p, low_memory=False)
        d["source_file"] = p.name
        frames.append(d)
    if not frames:
        raise RuntimeError("No NVLHX dashboard files found")
    return pd.concat(frames, ignore_index=True, sort=False)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard-data", default=r"R:\Products\NVL\NVL-AX\Analysis\Elastomer and SAATOM Vmin\data")
    ap.add_argument("--nvlax-source", default=r"R:\Products\NVL\NVL-AX\Weekly data pull")
    ap.add_argument("--nvlax-days", type=int, default=30)
    ap.add_argument("--output-dir", default=r"R:\Products\NVL\NVL-AX\Analysis\NVLHX_SAATOM_Vmin_analysis")
    a = ap.parse_args()

    dashboard = Path(a.dashboard_data)
    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    df = read_dashboard_files(dashboard)
    df["test_end"] = pd.to_datetime(df["test_end_date"], errors="coerce")
    df["freq"] = pd.to_numeric(df["FREQ"], errors="coerce")
    df["speed"] = pd.to_numeric(df["SPEED"], errors="coerce")
    df["counter"] = pd.to_numeric(df["pcs_sktes11"], errors="coerce")
    df["vmin"] = pd.to_numeric(df["VMIN"], errors="coerce")
    df["fem"] = pd.to_numeric(df["FEM"], errors="coerce")
    df["calculated_speed"] = df["vmin"] / df["fem"]
    df["speed"] = df["speed"].fillna(df["calculated_speed"])

    u2 = streaming_nvlax_u2(Path(a.nvlax_source), a.nvlax_days)
    u2["test_end"] = pd.to_datetime(u2["test_end"], errors="coerce", utc=True)
    u2["day"] = u2["test_end"].dt.date
    ref_by_day = u2.groupby("day")["ratio_fem950"].median()
    df["day"] = df["test_end"].dt.date

    overall_ref = u2["ratio_fem950"].median()
    df["nvlax_u2_reference"] = df["day"].map(ref_by_day).fillna(overall_ref)
    df["normalized_to_nvlax_u2"] = df["speed"] / df["nvlax_u2_reference"]

    candidate3600 = df[df["freq"].sub(3.6).abs() < 0.05].copy()
    df3600 = candidate3600[candidate3600["vmin"].gt(0) & candidate3600["fem"].gt(0) & candidate3600["speed"].gt(0) & candidate3600["normalized_to_nvlax_u2"].gt(0)].copy()
    df3600 = df3600.dropna(subset=["tiu", "elastomer_sheet", "speed"])
    df3600.to_csv(out / "nvlhx_saatom_elastomer_unit_data.csv", index=False)

    rows = []
    for (tiu, sheet), g in df3600.groupby(["tiu", "elastomer_sheet"], dropna=False):
        g = g.dropna(subset=["counter", "speed"]).sort_values("counter")
        if len(g) < 2:
            continue
        x = g["counter"].to_numpy(float)
        y = g["normalized_to_nvlax_u2"].to_numpy(float)
        slope = np.polyfit(x, y, 1)[0] if len(x) >= 2 and np.isfinite(x).all() and np.isfinite(y).all() else np.nan
        rows.append({
            "facility": g["facility"].dropna().iloc[0] if len(g) else "",
            "tiu": tiu,
            "elastomer_sheet": sheet,
            "units": len(g),
            "median_speed": g["speed"].median(),
            "p95_speed": g["speed"].quantile(.95),
            "max_speed": g["speed"].max(),
            "median_normalized": g["normalized_to_nvlax_u2"].median(),
            "p95_normalized": g["normalized_to_nvlax_u2"].quantile(.95),
            "max_normalized": g["normalized_to_nvlax_u2"].max(),
            "min_counter": g["counter"].min(),
            "max_counter": g["counter"].max(),
            "counter_range": g["counter"].max() - g["counter"].min(),
            "normalized_slope_per_socket": slope,
            "first_date": g["test_end"].min(),
            "last_date": g["test_end"].max(),
        })
    ranking = pd.DataFrame(rows).sort_values(["p95_normalized", "normalized_slope_per_socket"], ascending=False)
    ranking.to_csv(out / "nvlhx_saatom_elastomer_hardware_ranking.csv", index=False)

    daily = df3600.groupby("test_end").agg(
        median_speed=("speed", "median"),
        median_normalized=("normalized_to_nvlax_u2", "median"),
        p95_normalized=("normalized_to_nvlax_u2", lambda s: s.quantile(.95)),
        units=("visual_id", "count"),
    ).reset_index()

    pair_summary = df3600.groupby(["facility", "tiu", "elastomer_sheet"], dropna=False).agg(
        units=("visual_id", "size"),
        median_normalized=("normalized_to_nvlax_u2", "median"),
        median_speed=("speed", "median"),
        median_vmin=("vmin", "median"),
        min_counter=("counter", "min"),
        max_counter=("counter", "max"),
        first_date=("test_end", "min"),
        last_date=("test_end", "max"),
    ).reset_index()

    eligible_pairs = pair_summary[pair_summary["units"] >= 300].copy()
    if eligible_pairs.empty:
        eligible_pairs = pair_summary[pair_summary["units"] >= 100].copy()

    socket_comparison = pd.DataFrame()
    life = pd.DataFrame()
    if not eligible_pairs.empty:
        low_row = eligible_pairs.sort_values("median_normalized", ascending=True).iloc[0]
        high_row = eligible_pairs.sort_values("median_normalized", ascending=False).iloc[0]
        low_key = (str(low_row["tiu"]), str(low_row["elastomer_sheet"]))
        high_key = (str(high_row["tiu"]), str(high_row["elastomer_sheet"]))

        low_df = df3600[(df3600["tiu"] == low_key[0]) & (df3600["elastomer_sheet"] == low_key[1])].copy()
        high_df = df3600[(df3600["tiu"] == high_key[0]) & (df3600["elastomer_sheet"] == high_key[1])].copy()

        comparison_rows = []
        life_rows = []
        for label, g in [("LOW normalized", low_df), ("HIGH normalized", high_df)]:
            g = g.dropna(subset=["counter", "speed", "vmin", "normalized_to_nvlax_u2"]).sort_values("counter")
            comparison_rows.append({
                "class": label,
                "facility": str(g["facility"].dropna().iloc[0]) if len(g) else "",
                "tiu": str(g["tiu"].iloc[0]) if len(g) else "",
                "elastomer_sheet": str(g["elastomer_sheet"].iloc[0]) if len(g) else "",
                "units": len(g),
                "median_speed": g["speed"].median(),
                "median_vmin": g["vmin"].median(),
                "median_normalized": g["normalized_to_nvlax_u2"].median(),
                "min_counter": g["counter"].min(),
                "max_counter": g["counter"].max(),
                "counter_range": g["counter"].max() - g["counter"].min(),
                "first_date": g["test_end"].min(),
                "last_date": g["test_end"].max(),
            })
            if len(g) >= 5:
                g["life_quintile"] = pd.qcut(g["counter"], q=5, duplicates="drop")
                quintile = g.groupby("life_quintile", observed=True).agg(
                    median_counter=("counter", "median"), median_speed=("speed", "median"),
                    median_vmin=("vmin", "median"), median_normalized=("normalized_to_nvlax_u2", "median"),
                    units=("visual_id", "size"),
                ).reset_index()
                for _, r in quintile.iterrows():
                    life_rows.append({"class": label, "median_counter": r["median_counter"], "median_speed": r["median_speed"], "median_vmin": r["median_vmin"], "median_normalized": r["median_normalized"], "units": r["units"]})

        socket_comparison = pd.DataFrame(comparison_rows)
        socket_comparison.to_csv(out / "nvlhx_saatom_low_vs_high_elastomer_sockets.csv", index=False)
        life = pd.DataFrame(life_rows)
        life.to_csv(out / "nvlhx_saatom_high_low_socket_life_by_counter.csv", index=False)

    fig = make_subplots(rows=4, cols=1, shared_xaxes=False, vertical_spacing=.07,
                        subplot_titles=("Daily median SA-Atom Vmin/FEM and P95", "Vmin/FEM vs elastomer socket counter", "Maximum hardware impact ranking", "Low vs high elastomer sockets and bad-socket degradation"))
    fig.add_trace(go.Scatter(x=daily["test_end"], y=daily["median_speed"], mode="lines+markers", name="Median Vmin/FEM", line={"color":"#003C71"}), row=1, col=1)
    fig.add_trace(go.Scatter(x=daily["test_end"], y=daily["median_normalized"], mode="lines+markers", name="Median normalized to NVLAX U2", line={"color":"#177245"}), row=1, col=1)

    scatter = df3600.dropna(subset=["counter", "normalized_to_nvlax_u2"])
    fig.add_trace(go.Scattergl(x=scatter["counter"], y=scatter["normalized_to_nvlax_u2"], mode="markers",
                               marker={"size":5, "opacity":.45, "color":"#c0392b"},
                               text=scatter["tiu"] + " | " + scatter["elastomer_sheet"], name="Unit points"), row=2, col=1)

    top = ranking.head(30)
    fig.add_trace(go.Bar(x=top["tiu"] + " | " + top["elastomer_sheet"], y=top["p95_normalized"],
                         name="P95 normalized", marker={"color":"#c0392b"}), row=3, col=1)

    if not socket_comparison.empty:
        fig.add_trace(go.Bar(x=socket_comparison["class"], y=socket_comparison["median_normalized"],
                             text=socket_comparison["tiu"] + " | " + socket_comparison["elastomer_sheet"],
                             textposition="outside", name="Median normalized Vmin",
                             marker={"color":["#177245", "#c0392b"]}), row=4, col=1)
        if not life.empty:
            for label, color in [("LOW normalized", "#177245"), ("HIGH normalized", "#c0392b")]:
                z = life[life["class"] == label].copy()
                if not z.empty:
                    fig.add_trace(go.Scatter(x=z["median_counter"], y=z["median_normalized"], mode="lines+markers",
                                             name=label + " socket life", line={"color":color}), row=4, col=1)

    fig.update_layout(template="plotly_white", height=1500, title="NVLHX SA-Atom Vmin: elastomer degradation and hardware impact", barmode="group")
    fig.update_yaxes(title_text="Vmin / FEM", row=1, col=1)
    fig.update_xaxes(title_text="Test date", row=1, col=1)
    fig.update_xaxes(title_text="pcs_sktes11 socket counter", row=2, col=1)
    fig.update_yaxes(title_text="Normalized to NVLAX U2", row=2, col=1)
    fig.update_xaxes(title_text="TIU | Elastomer sheet", row=3, col=1)
    fig.update_yaxes(title_text="P95 normalized ratio", row=3, col=1)
    fig.update_xaxes(title_text="Socket class / socket counter", row=4, col=1)
    fig.update_yaxes(title_text="Normalized to NVLAX U2", row=4, col=1)

    html = out / "nvlhx_saatom_elastomer_report.html"
    fig.write_html(html, include_plotlyjs="cdn")

    print("NVLHX 3.6 GHz unit-frequency rows:", len(df3600))
    print("Unique visual IDs:", df3600["visual_id"].nunique())
    print("Unique TIUs:", df3600["tiu"].nunique())
    print("Unique elastomer sheets:", df3600["elastomer_sheet"].nunique())
    print("Date range:", df3600["test_end"].min(), "to", df3600["test_end"].max())
    print("NVLAX U2 reference median:", overall_ref)
    print("Hardware ranking:", ranking.head(10)[["facility","tiu","elastomer_sheet","p95_normalized","normalized_slope_per_socket","max_counter"]].to_dict("records"))
    print("Unit CSV:", out / "nvlhx_saatom_elastomer_unit_data.csv")
    print("Ranking CSV:", out / "nvlhx_saatom_elastomer_hardware_ranking.csv")
    print("HTML:", html)
    print("3.6 GHz candidate rows:", len(candidate3600))
    print("Negative or non-positive rows excluded:", len(candidate3600) - len(df3600))

    if not socket_comparison.empty:
        print("Low/high socket comparison:", socket_comparison[["class","facility","tiu","elastomer_sheet","units","median_vmin","median_speed","median_normalized","min_counter","max_counter"]].to_dict("records"))


if __name__ == "__main__":
    main()
