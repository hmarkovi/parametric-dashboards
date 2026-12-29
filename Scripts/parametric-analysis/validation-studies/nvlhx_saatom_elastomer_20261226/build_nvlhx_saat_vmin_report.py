from __future__ import annotations

import argparse
import csv
import glob
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots


def find_column(cols: list[str], needles: list[str]) -> str | None:
    upper = [(c, c.upper()) for c in cols]
    for n in needles:
        n = n.upper()
        for c, u in upper:
            if n in u:
                return c
    return None


def add_first(df: pd.DataFrame, label: str, candidates: list[str]) -> pd.Series:
    return pd.to_numeric(df[candidates].bfill(axis=1).iloc[:, 0], errors="coerce") if candidates else pd.Series(np.nan, index=df.index)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source-dir", default=r"R:\Products\NVL\NVL-AX\Weekly data pull")
    ap.add_argument("--output-dir", default=r"R:\Products\NVL\NVL-AX\Analysis\NVLHX_SAATOM_Vmin_analysis")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--elastomer-csv", default="")
    args = ap.parse_args()

    source = Path(args.source_dir)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    files = sorted(glob.glob(str(source / "Vmin_2026*.csv")))[-args.days:]
    if not files:
        raise SystemExit("No Vmin_2026*.csv files found")

    records = []

    def first_index(header: list[str], exact: list[str], contains: list[str] | None = None) -> int | None:
        hm = {c.strip().upper(): i for i, c in enumerate(header)}
        for name in exact:
            if name.upper() in hm:
                return hm[name.upper()]
        if contains:
            for i, c in enumerate(header):
                u = c.upper()
                if all(k.upper() in u for k in contains):
                    return i
        return None

    for f in files:
        with open(f, "r", encoding="utf-8-sig", newline="") as h:
            reader = csv.reader(h)
            try:
                header = next(reader)
            except StopIteration:
                continue
            vid_i = first_index(header, ["VISUAL_ID"])
            lot_i = first_index(header, ["LOTFROMFS"])
            program_i = first_index(header, ["Program Name_CLASSHOT"])
            end_i = first_index(header, ["LOTS End Date Time_CLASSHOT"])
            tiu_i = first_index(header, ["TIU Personality Card ID_CLASSHOT"])
            socket_i = first_index(header, ["Socket Id_CLASSHOT"])
            u2_i = first_index(header, ["SORT_LOT_U1.U2", "Lot_SORT_U1.U2"])

            vmin_i = None
            fem_i = None
            vmin_candidates = [i for i, c in enumerate(header) if "ILAS_SAAT0_" in c.upper() and c.upper().endswith("_VMIN")]
            for i in vmin_candidates:
                u = header[i].upper()
                if "F5" in u and "3.600" in u:
                    vmin_i = i
                    break
            if vmin_i is None:
                for i in vmin_candidates:
                    if "F5" in header[i].upper():
                        vmin_i = i
                        break

            fem_candidates = [i for i, c in enumerate(header) if "FEM" in c.upper() and "950MV" in c.upper()]
            for i in fem_candidates:
                if "HVT_ATOMALL" in header[i].upper():
                    fem_i = i
                    break
            if fem_i is None and fem_candidates:
                fem_i = fem_candidates[0]

            for row in reader:
                if not row:
                    continue

                def value(i: int | None) -> str:
                    return row[i].strip() if i is not None and i < len(row) else ""

                program = value(program_i)
                is_nvlhx = "NVLHX" in program.upper()
                is_nvlax = "NVLAX" in program.upper()
                u2_value = value(u2_i)
                is_u2 = bool(u2_value and u2_value.upper() != "NAN")
                if not (is_nvlhx or (is_nvlax and is_u2)):
                    continue

                records.append({
                    "VISUAL_ID": value(vid_i),
                    "LOTFROMFS": value(lot_i),
                    "Program Name_CLASSHOT": program,
                    "LOTS End Date Time_CLASSHOT": value(end_i),
                    "TIU": value(tiu_i),
                    "SOCKET": value(socket_i),
                    "SAAT_VMIN": value(vmin_i),
                    "FEM_950MV": value(fem_i),
                    "__source_file": Path(f).name,
                })

    if not records:
        raise SystemExit("No NVLHX or NVLAX-U2 records found")

    df = pd.DataFrame(records)
    cols = list(df.columns)
    vid = "VISUAL_ID"
    lot = "LOTFROMFS"
    program = "Program Name_CLASSHOT"
    end = "LOTS End Date Time_CLASSHOT"
    tiu = "TIU"
    socket = "SOCKET"

    df["SAAT_VMIN"] = pd.to_numeric(df["SAAT_VMIN"], errors="coerce")
    df["FEM_950MV"] = pd.to_numeric(df["FEM_950MV"], errors="coerce")
    df["SAAT_RATIO_FEM950"] = df["SAAT_VMIN"] / df["FEM_950MV"]
    df["test_end"] = pd.to_datetime(df[end], errors="coerce", utc=True) if end else pd.NaT

    p = df[program].astype(str)
    nvlhx = df[p.str.contains("NVLHX", case=False, na=False)].copy()
    nvlax_u2 = df[p.str.contains("NVLAX", case=False, na=False)].copy()

    ref_by_day = nvlax_u2.groupby(nvlax_u2["test_end"].dt.date)["SAAT_RATIO_FEM950"].median().rename("reference_ratio_by_day")
    nvlhx["__day"] = nvlhx["test_end"].dt.date
    nvlhx = nvlhx.join(ref_by_day, on="__day")
    nvlhx["normalized_to_nvlax_u2"] = nvlhx["SAAT_RATIO_FEM950"] / nvlhx["reference_ratio_by_day"]

    nvlhx["TIU"] = nvlhx[tiu].astype(str) if tiu else ""
    nvlhx["SOCKET"] = nvlhx[socket].astype(str) if socket else ""

    keep = [vid, lot, program, "test_end", "SAAT_VMIN", "FEM_950MV", "SAAT_RATIO_FEM950", "reference_ratio_by_day", "normalized_to_nvlax_u2", "TIU", "SOCKET", "__source_file"]
    nvlhx = nvlhx[[c for c in keep if c in nvlhx.columns]].copy()

    nvlhx.to_csv(out / "nvlhx_saatom_unit_raw.csv", index=False)

    hw = nvlhx.dropna(subset=["TIU", "normalized_to_nvlax_u2"])
    hw = hw[hw["TIU"].str.lower().ne("nan")]
    ranked = hw.groupby(["TIU", "SOCKET"], dropna=False).agg(
        units=("normalized_to_nvlax_u2", "count"),
        median_normalized=("normalized_to_nvlax_u2", "median"),
        p95_normalized=("normalized_to_nvlax_u2", lambda s: s.quantile(.95)),
        max_normalized=("normalized_to_nvlax_u2", "max"),
        first_date=("test_end", "min"),
        last_date=("test_end", "max"),
    ).reset_index().sort_values("p95_normalized", ascending=False)
    ranked.to_csv(out / "nvlhx_saatom_hardware_ranking.csv", index=False)

    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=.08,
                        subplot_titles=("NVLHX SA-Atom normalized Vmin ratio", "Hardware TIU ranking"))
    daily = nvlhx.dropna(subset=["test_end", "normalized_to_nvlax_u2"]).groupby("test_end").agg(
        median=("normalized_to_nvlax_u2", "median"), p05=("normalized_to_nvlax_u2", lambda s: s.quantile(.05)), p95=("normalized_to_nvlax_u2", lambda s: s.quantile(.95)))
    fig.add_trace(go.Scatter(x=daily.index, y=daily["median"], mode="lines+markers", name="Daily median", line={"color":"#003C71"}), row=1, col=1)
    fig.add_trace(go.Scatter(x=daily.index, y=daily["p95"], mode="lines", name="P95", line={"dash":"dot"}), row=1, col=1)
    top = ranked.head(30)
    fig.add_trace(go.Bar(x=top["TIU"] + " | " + top["SOCKET"], y=top["p95_normalized"], name="P95 normalized by TIU", marker={"color":"#c0392b"}), row=2, col=1)
    fig.update_layout(template="plotly_white", height=900, title="NVLHX SA-Atom Vmin - U2-normalized / hardware impact", barmode="group")
    fig.update_yaxes(title_text="NVLHX / NVLAX-U2", row=1, col=1)
    fig.update_yaxes(title_text="P95 normalized ratio", row=2, col=1)
    html = out / "nvlhx_saatom_elastomer_report.html"
    fig.write_html(html, include_plotlyjs="cdn")

    print("files", len(files))
    print("nvlhx_units", nvlhx[vid].nunique() if vid else len(nvlhx))
    print("nvlax_u2_units", nvlax_u2[vid].nunique() if vid else len(nvlax_u2))
    print("sa-at vmin: ILAS_SAAT0_F5_Freq3.600_C0_Vmin when present")
    print("fem reference: HVT_ATOMALL FEM 950MV from Sort U1.U2")
    print("output", html)


if __name__ == "__main__":
    main()
