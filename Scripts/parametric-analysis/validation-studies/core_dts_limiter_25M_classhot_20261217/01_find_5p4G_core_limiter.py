"""Find the predominant Core Vmin limiter (ILAS _Setter) at 5.4 GHz in the daily POR file for 25M Class TPs."""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

DAILY = r"R:\Products\NVL\NVL-AX\Weekly data pull\Vmin_20261217.csv"
OUT = Path(__file__).resolve().parent / "limiter_5p4G"
PROGRAM_COL = "Program Name_CLASSHOT"
FREQ = "Freq5.400"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default=DAILY)
    parser.add_argument("--programs", nargs="+", default=["NVLAX62A0H25M10S649", "NVLAX62A0H25M20S651"])
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)

    header = pd.read_csv(args.input, nrows=0).columns.tolist()
    ilas = [c for c in header if c.startswith("ILAS_CR") and FREQ in c]
    cols = ["VISUAL_ID", "LOTFROMFS", PROGRAM_COL, "FUNCTIONAL_BIN_CLASSHOT"] + ilas
    daily = pd.read_csv(args.input, usecols=cols, dtype=str, low_memory=False)

    frames = []
    for prog in args.programs:
        sub = daily[daily[PROGRAM_COL].eq(prog)]
        for core in range(4):
            setter = f"ILAS_CR{core}_F7_Flow1_{FREQ}_C{core}_Setter"
            vmin = f"ILAS_CR{core}_F7_Flow1_{FREQ}_C{core}_Vmin"
            part = pd.DataFrame({"program": prog, "lot": sub.LOTFROMFS.to_numpy(), "unit": sub.VISUAL_ID.to_numpy(),
                                 "core": core, "setter_path": sub[setter].to_numpy(),
                                 "vmin": pd.to_numeric(sub[vmin], errors="coerce").to_numpy()})
            frames.append(part)
    cells = pd.concat(frames, ignore_index=True)
    cells = cells[cells.setter_path.notna() & cells.setter_path.str.strip().ne("") & cells.vmin.notna()].copy()
    cells["instance"] = cells.setter_path.str.split("::").str[-1]
    cells["fct"] = cells.instance.str.contains("FCT")
    cells.to_csv(OUT / "limiter_cells_5p4G.csv", index=False)

    summary = []
    for prog, grp in cells.groupby("program"):
        by_inst = grp.groupby(["instance", "setter_path"]).agg(cells=("unit", "size"), units=("unit", "nunique"),
                                                               median_vmin=("vmin", "median")).reset_index()
        by_inst["share_of_cells"] = by_inst.cells / len(grp)
        by_inst["program"] = prog
        # per-unit worst core (highest Vmin) limiter
        worst = grp.loc[grp.groupby("unit").vmin.idxmax()]
        by_inst["units_where_worst_core_limiter"] = by_inst.setter_path.map(worst.setter_path.value_counts()).fillna(0).astype(int)
        by_inst["share_of_units_worst_core"] = by_inst.units_where_worst_core_limiter / worst.shape[0]
        summary.append(by_inst.sort_values("cells", ascending=False))
    summary = pd.concat(summary, ignore_index=True)
    summary.to_csv(OUT / "limiter_instance_summary_5p4G.csv", index=False)

    pd.set_option("display.width", 250, "display.max_colwidth", 90)
    for prog, grp in summary.groupby("program"):
        print("=====", prog, "units", cells[cells.program.eq(prog)].unit.nunique(), "cells", grp.cells.sum())
        print(grp[["instance", "cells", "units", "share_of_cells", "units_where_worst_core_limiter", "share_of_units_worst_core"]]
              .head(6).round(3).to_string(index=False))
        sub = cells[cells.program.eq(prog)]
        top = grp.iloc[0].instance
        print("top instance by core:", sub[sub.instance.eq(top)].core.value_counts().sort_index().to_dict(),
              "| all cells by core:", sub.core.value_counts().sort_index().to_dict())
        print("top setter path:", grp.iloc[0].setter_path)


if __name__ == "__main__":
    main()
